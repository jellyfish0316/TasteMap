import { collectionApi, placeApi, socialApi } from "@tastemap/api-client";
import type { Collection } from "@tastemap/types";
import { useEffect, useState } from "react";
import { FlatList, Pressable, StyleSheet, Text, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { CollectionDetailModal, CollectionRow } from "@/components/CollectionDetailView";
import { PlaceDetailSheet } from "@/components/PlaceDetailSheet";
import { Avatar, EmptyState } from "@/components/mobileUi";
import { useAuthStore } from "@/stores/authStore";

function Stat({ value, label }: { value: number; label: string }) {
  return (
    <View className="flex-1 items-center">
      <Text className="font-sans text-2xl font-extrabold text-ink">{value}</Text>
      <Text className="mt-1 font-sans text-xs text-ink-3">{label}</Text>
    </View>
  );
}

export default function ProfileScreen() {
  const { ready, token, user, logout } = useAuthStore();
  const [collections, setCollections] = useState<Collection[]>([]);
  const [detailId, setDetailId] = useState<string | null>(null);
  const [placeId, setPlaceId] = useState<string | null>(null);
  const [placeCount, setPlaceCount] = useState(0);
  const [followingCount, setFollowingCount] = useState(0);

  async function refresh() {
    if (!ready || !token) return;
    void collectionApi.list().then(setCollections).catch(() => setCollections([]));
    void placeApi.myMap().then((p) => setPlaceCount(p.length)).catch(() => setPlaceCount(0));
    void socialApi.following().then((f) => setFollowingCount(f.length)).catch(() => setFollowingCount(0));
  }

  useEffect(() => {
    void refresh();
  }, [ready, token]);

  return (
    <SafeAreaView edges={["top"]} className="flex-1 bg-bg">
      <FlatList
        data={collections}
        keyExtractor={(c) => c.id}
        contentContainerStyle={{ padding: 16, gap: 10 }}
        ListHeaderComponent={
          <View className="mb-2">
            <View className="items-center pt-2">
              <Avatar label={user?.display_name || user?.username || "?"} size={88} />
              <Text className="mt-3 font-sans text-2xl font-extrabold text-ink">
                {user?.display_name || user?.username || "—"}
              </Text>
              {user?.username && (
                <Text className="mt-1 font-sans text-base text-ink-3">@{user.username}</Text>
              )}
              {user?.email && (
                <Text className="mt-0.5 font-sans text-sm text-ink-4">{user.email}</Text>
              )}
            </View>
            <View className="mt-6 flex-row items-center rounded-md bg-surface-2 py-5 shadow-sh-1">
              <Stat value={collections.length} label="清單" />
              <View style={{ width: StyleSheet.hairlineWidth }} className="h-8 bg-line" />
              <Stat value={placeCount} label="地點" />
              <View style={{ width: StyleSheet.hairlineWidth }} className="h-8 bg-line" />
              <Stat value={followingCount} label="追蹤中" />
            </View>
            <View className="mt-6">
              <Text className="font-sans text-xs font-extrabold uppercase tracking-wide text-ink-3">
                我的清單
              </Text>
              <Text className="mt-1 font-sans text-sm text-ink-3">
                {collections.length} 個 collections
              </Text>
            </View>
          </View>
        }
        ListEmptyComponent={
          <EmptyState title="還沒有清單" body="建立一個清單，或搜尋店家直接存進地圖。" />
        }
        renderItem={({ item }) => <CollectionRow collection={item} onPress={() => setDetailId(item.id)} />}
        ListFooterComponent={
          <Pressable
            onPress={() => void logout()}
            className="mt-6 h-12 items-center justify-center rounded-md bg-danger-bg"
          >
            <Text className="font-sans text-sm font-bold text-danger">登出</Text>
          </Pressable>
        }
      />
      <CollectionDetailModal
        collectionId={detailId}
        onClose={() => setDetailId(null)}
        onChanged={() => void refresh()}
        onOpenPlace={(id) => setPlaceId(id)}
      />
      <PlaceDetailSheet placeId={placeId} onClose={() => setPlaceId(null)} />
    </SafeAreaView>
  );
}
