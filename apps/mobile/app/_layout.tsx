import "../global.css";
// Side-effect: configure the shared API client (base URL, token, 401 handler)
// before any screen makes a request.
import "@/lib/api";

import * as Linking from "expo-linking";
import { Stack, useRouter, useSegments } from "expo-router";
import { useCallback, useEffect, useRef } from "react";
import { GestureHandlerRootView } from "react-native-gesture-handler";
import { SafeAreaProvider } from "react-native-safe-area-context";

import { ImportBackgroundIndicator } from "@/components/ImportBackgroundIndicator";
import { ImportFlowModal } from "@/components/ImportFlowModal";
import { getImportUrlFromLink } from "@/lib/incomingImportUrl";
import { useAuthStore } from "@/stores/authStore";
import { useImportStore } from "@/stores/importStore";

export default function RootLayout() {
  const { ready, token, bootstrap } = useAuthStore();
  const startImport = useImportStore((s) => s.startImport);
  const loadJobs = useImportStore((s) => s.loadJobs);
  const segments = useSegments();
  const router = useRouter();
  const pendingImportUrl = useRef<string | null>(null);
  const lastImportLink = useRef<string | null>(null);

  const queueImportLink = useCallback(
    (link: string | null) => {
      if (!link) return;
      if (lastImportLink.current === link) return;
      const importUrl = getImportUrlFromLink(link);
      if (!importUrl) return;
      lastImportLink.current = link;
      pendingImportUrl.current = importUrl;
      if (token) {
        pendingImportUrl.current = null;
        void startImport(importUrl);
      }
    },
    [startImport, token],
  );

  // Restore any saved session on launch.
  useEffect(() => {
    void bootstrap();
  }, [bootstrap]);

  // Once signed in, load recent import jobs so the queue + floating pill reflect
  // work from a previous session (e.g. a job still waiting to be reviewed).
  useEffect(() => {
    if (token) void loadJobs();
  }, [token, loadJobs]);

  // Accept tastemap://import?url=... from iOS share extension or other deep links.
  useEffect(() => {
    void Linking.getInitialURL().then(queueImportLink);
    const subscription = Linking.addEventListener("url", ({ url }) => queueImportLink(url));
    return () => subscription.remove();
  }, [queueImportLink]);

  // If a share arrives before auth is ready, start it as soon as the user is signed in.
  useEffect(() => {
    if (!token || !pendingImportUrl.current) return;
    const importUrl = pendingImportUrl.current;
    pendingImportUrl.current = null;
    void startImport(importUrl);
  }, [startImport, token]);

  // Redirect based on auth: signed-out users to /login, signed-in users away
  // from it. Wait until bootstrap finished so we don't flicker.
  useEffect(() => {
    if (!ready) return;
    const inAuthGroup = segments[0] === "login";
    if (!token && !inAuthGroup) {
      router.replace("/login");
    } else if (token && inAuthGroup) {
      router.replace("/");
    }
  }, [ready, token, segments, router]);

  return (
    <GestureHandlerRootView style={{ flex: 1 }}>
      <SafeAreaProvider>
        <Stack screenOptions={{ headerShown: false }}>
          <Stack.Screen name="(tabs)" />
          <Stack.Screen name="login" />
        </Stack>
        {/* Global import surfaces: the sheet + the cross-screen progress pill. Only
            once signed in — they read the import store, which is empty otherwise. */}
        {token && (
          <>
            <ImportFlowModal />
            <ImportBackgroundIndicator />
          </>
        )}
      </SafeAreaProvider>
    </GestureHandlerRootView>
  );
}
