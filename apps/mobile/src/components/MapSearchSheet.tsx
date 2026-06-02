import { errorMessage, placeApi } from "@tastemap/api-client";
import type { PlaceCandidate } from "@tastemap/types";
import { useEffect, useState } from "react";
import {
  FlatList,
  KeyboardAvoidingView,
  Modal,
  Platform,
  Pressable,
  Text,
  View,
} from "react-native";

import { Badge, EmptyState, Field } from "@/components/mobileUi";

function placeSearchError(err: unknown): string {
  const message = errorMessage(err, "搜尋失敗");
  if (message.includes("GOOGLE_PLACES_API_KEY")) {
    return "手動搜尋需要 GOOGLE_PLACES_API_KEY。現在可先用 FAKE_IMPORTS=true 的匯入流程測試，不需要實作 parser。";
  }
  if (message.includes("400") || message.toLowerCase().includes("bad request")) {
    return "Google Places 搜尋暫時無法使用。請確認後端有設定 GOOGLE_PLACES_API_KEY，或先使用 fake import 流程。";
  }
  return message;
}

/**
 * Google-Maps-style search: a fixed half-height sheet pinned to the bottom of the
 * map. The top half stays transparent so the map (and its camera animation) is
 * visible while you search. Tap a result to hand it up — the map then flies there
 * and drops a temporary pin. Tap the backdrop or the × to dismiss.
 */
export function MapSearchSheet({
  visible,
  onClose,
  onPick,
}: {
  visible: boolean;
  onClose: () => void;
  onPick: (place: PlaceCandidate) => void;
}) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<PlaceCandidate[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!visible) {
      setQuery("");
      setResults([]);
      setError(null);
      return;
    }
    const term = query.trim();
    if (term.length < 2) {
      setResults([]);
      return;
    }
    const t = setTimeout(() => {
      setError(null);
      void placeApi
        .search(term, "Taipei")
        .then(setResults)
        .catch((err) => {
          setResults([]);
          setError(placeSearchError(err));
        });
    }, 300);
    return () => clearTimeout(t);
  }, [query, visible]);

  return (
    <Modal visible={visible} animationType="slide" transparent onRequestClose={onClose}>
      {/* Transparent top half: tapping it dismisses, and the live map shows through. */}
      <Pressable className="flex-1" onPress={onClose} />
      <KeyboardAvoidingView
        behavior={Platform.OS === "ios" ? "padding" : undefined}
        className="h-1/2"
      >
        <View className="flex-1 rounded-t-xl bg-bg shadow-sh-3">
          <View className="flex-row items-center justify-between px-4 pb-2 pt-3">
            <Text className="font-sans text-xl font-extrabold text-ink">搜尋地點</Text>
            <Pressable onPress={onClose} hitSlop={8}>
              <Text className="font-sans text-2xl text-ink-3">×</Text>
            </Pressable>
          </View>

          <FlatList
            data={results}
            keyExtractor={(item) => item.google_place_id}
            keyboardShouldPersistTaps="handled"
            keyboardDismissMode="on-drag"
            contentContainerStyle={{ paddingHorizontal: 16, paddingBottom: 24, gap: 10 }}
            ListHeaderComponent={
              <View className="gap-3 pb-2">
                <Field
                  value={query}
                  onChangeText={setQuery}
                  autoFocus
                  autoCapitalize="none"
                  placeholder="店名、地址或關鍵字"
                />
                {error && <EmptyState title="搜尋失敗" body={error} />}
              </View>
            }
            ListEmptyComponent={
              query.trim().length >= 2 && !error ? (
                <EmptyState title="沒有結果" body="換個店名或地址試試。" />
              ) : null
            }
            renderItem={({ item }) => (
              <Pressable
                onPress={() => onPick(item)}
                className="rounded-md bg-surface p-4 shadow-sh-1"
              >
                <Text className="font-sans text-base font-extrabold text-ink">{item.name}</Text>
                {item.address && (
                  <Text className="mt-1 font-sans text-sm leading-5 text-ink-3">
                    {item.address}
                  </Text>
                )}
                <View className="mt-3 flex-row gap-2">
                  {item.rating != null && <Badge tone="ok">★ {item.rating}</Badge>}
                  {item.user_rating_count != null && (
                    <Badge>{item.user_rating_count.toLocaleString()} 則評論</Badge>
                  )}
                </View>
              </Pressable>
            )}
          />
        </View>
      </KeyboardAvoidingView>
    </Modal>
  );
}
