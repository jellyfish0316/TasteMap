import { Pressable, Text, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { useImportStore } from "@/stores/importStore";

/**
 * Floating pill that summarises the import queue across every screen. While jobs
 * run the user is free to use other tabs; the pill counts what's importing vs.
 * ready to review and reopens the import sheet (its list view) on tap. Mounted
 * once in the root layout.
 */
export function ImportBackgroundIndicator() {
  const jobs = useImportStore((s) => s.jobs);
  const modalVisible = useImportStore((s) => s.modalVisible);
  const indicatorDismissed = useImportStore((s) => s.indicatorDismissed);
  const openModal = useImportStore((s) => s.openModal);
  const dismissIndicator = useImportStore((s) => s.dismissIndicator);

  const working = jobs.filter((j) => j.status === "pending" || j.status === "running").length;
  const ready = jobs.filter((j) => j.status === "succeeded").length;
  const failed = jobs.filter((j) => j.status === "failed").length;

  // Hide while the sheet is open (it shows the same state), when dismissed, or
  // when there's nothing worth reporting.
  if (modalVisible || indicatorDismissed || working + ready + failed === 0) return null;

  const parts: string[] = [];
  if (working) parts.push(`匯入中 ${working}`);
  if (ready) parts.push(`待查看 ${ready}`);
  if (failed) parts.push(`失敗 ${failed}`);

  return (
    <SafeAreaView
      edges={["bottom"]}
      pointerEvents="box-none"
      className="absolute bottom-0 left-0 right-0 items-center"
    >
      <View className="mb-24 max-w-[92%] flex-row items-center gap-3 rounded-pill bg-ink px-4 py-3 shadow-sh-3">
        <Pressable onPress={openModal} hitSlop={8} className="flex-row items-center gap-2">
          {working > 0 && <View className="h-2 w-2 rounded-full bg-accent" />}
          <Text className="font-sans text-xs font-extrabold text-surface">
            {parts.join(" · ")}
            {ready > 0 ? " — 查看" : ""}
          </Text>
        </Pressable>

        <Pressable onPress={dismissIndicator} hitSlop={8} accessibilityLabel="關閉提示">
          <Text className="font-sans text-sm font-bold text-ink-3">×</Text>
        </Pressable>
      </View>
    </SafeAreaView>
  );
}
