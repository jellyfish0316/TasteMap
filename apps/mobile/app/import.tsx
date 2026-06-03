import { Redirect } from "expo-router";

// Deep-link sink for tastemap://import?url=...
// The import itself is kicked off by the Linking listener in app/_layout.tsx;
// this route exists only so Expo Router resolves the `import` path instead of
// rendering its built-in "Unmatched Route" screen. Bounce straight to the map
// (the auth effect in _layout will send signed-out users to /login).
export default function ImportDeepLink() {
  return <Redirect href="/" />;
}
