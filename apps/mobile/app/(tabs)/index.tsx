import { collectionApi, socialApi } from "@tastemap/api-client";
import { colors } from "@tastemap/tokens";
import type { Collection, FeedItem, PlaceCandidate, PlaceSummary } from "@tastemap/types";
import { useEffect, useMemo, useRef, useState } from "react";
import { FlatList, Modal, Platform, Pressable, Text, View } from "react-native";
import MapView, { Marker, PROVIDER_DEFAULT, type Region } from "react-native-maps";
import { SafeAreaView } from "react-native-safe-area-context";

import { CollectionDetailModal, CollectionRow } from "@/components/CollectionDetailView";
import { MapSearchSheet } from "@/components/MapSearchSheet";
import { PlaceDetailSheet } from "@/components/PlaceDetailSheet";
import { PlaceSearchModal } from "@/components/PlaceSearchModal";
import { Avatar, EmptyState, IconButton } from "@/components/mobileUi";
import { useAuthStore } from "@/stores/authStore";
import { useImportStore } from "@/stores/importStore";
import { useMapStore } from "@/stores/mapStore";

const INITIAL_REGION = {
  latitude: 25.033,
  longitude: 121.5654,
  latitudeDelta: 0.08,
  longitudeDelta: 0.08,
};

type MapPin = PlaceSummary & {
  lat: number;
  lng: number;
  isMine: boolean;
  isFollowing: boolean;
};

function validCoordinate(pin: {
  lat: number | null;
  lng: number | null;
}): { lat: number; lng: number } | null {
  const lat = Number(pin.lat);
  const lng = Number(pin.lng);
  if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
  if (lat < -90 || lat > 90 || lng < -180 || lng > 180) return null;
  return { lat, lng };
}

export default function MapScreen() {
  const { ready, token } = useAuthStore();
  const { pins, minePins, followingPins, fetchMap } = useMapStore();
  const [filter, setFilter] = useState<"all" | "mine" | "following">("all");
  const [selected, setSelected] = useState<PlaceSummary | null>(null);
  const [collections, setCollections] = useState<Collection[]>([]);
  const [feed, setFeed] = useState<FeedItem[]>([]);
  const [collectionsOpen, setCollectionsOpen] = useState(false);
  const [collectionDetail, setCollectionDetail] = useState<{ id: string; editable: boolean } | null>(
    null,
  );
  // Opening the detail sheet has to wait for the collections sheet to finish
  // dismissing — presenting a pageSheet while another is mid-dismiss drops the
  // present on iOS (same hazard as closeAfterManage in CollectionDetailView).
  const pendingDetail = useRef<{ id: string; editable: boolean } | null>(null);
  const pendingImport = useRef(false);
  // Tapping a place inside a collection drops the list sheet down to reveal the
  // map (flown to the pin) and shows the place sheet. On iOS we can't present the
  // place sheet until the list sheet finishes dismissing (present-during-dismiss
  // is silently dropped), so the placeId waits here. reopenCollection remembers
  // which list to restore once the place sheet closes.
  const pendingSelectId = useRef<string | null>(null);
  const reopenCollection = useRef<{ id: string; editable: boolean } | null>(null);
  const [searchOpen, setSearchOpen] = useState(false);
  // A place picked from the map search: drives the temporary pin + the bottom card.
  const [searchPlace, setSearchPlace] = useState<PlaceCandidate | null>(null);
  // When true, the save-to-list sheet is open, seeded with `searchPlace`.
  const [saveOpen, setSaveOpen] = useState(false);
  const mapRef = useRef<MapView>(null);
  const openImport = useImportStore((s) => s.openModal);

  async function refresh() {
    if (!ready || !token) return;
    void fetchMap();
    void collectionApi.list().then(setCollections).catch(() => setCollections([]));
    void socialApi.feed().then(setFeed).catch(() => setFeed([]));
  }

  useEffect(() => {
    void refresh();
  }, [ready, token]);

  const minePinIds = useMemo(() => new Set(minePins.map((pin) => pin.id)), [minePins]);
  const followingPinIds = useMemo(
    () => new Set(followingPins.map((pin) => pin.id)),
    [followingPins],
  );

  const mapPins = useMemo<MapPin[]>(() => {
    return pins.flatMap((pin) => {
      const coordinate = validCoordinate(pin);
      if (!coordinate) return [];
      return [
        {
          ...pin,
          ...coordinate,
          isMine: minePinIds.has(pin.id),
          isFollowing: followingPinIds.has(pin.id),
        },
      ];
    });
  }, [followingPinIds, minePinIds, pins]);

  const visiblePins = useMemo(() => {
    if (filter === "mine") return mapPins.filter((pin) => pin.isMine);
    if (filter === "following") return mapPins.filter((pin) => pin.isFollowing);
    return mapPins;
  }, [filter, mapPins]);

  // react-native-maps@1.18 crashes on Fabric (Expo Go) when markers are
  // added/removed from a live map (NSRangeException in -[AIRMap insertReactSubview]).
  // Remount the map whenever the visible set changes instead of mutating it,
  // and keep the camera where the user left it via mapRegion.
  const mapRegion = useRef(INITIAL_REGION);
  const mapKey = useMemo(() => visiblePins.map((pin) => pin.id).join("|"), [visiblePins]);

  // Picked a place from the search sheet: fly the camera there (Google-Maps style)
  // and drop a temporary pin. We don't touch the marker set / mapKey here, so the
  // map instance stays mounted and animateToRegion works without the Fabric remount.
  function focusSearchPlace(place: PlaceCandidate) {
    const coordinate = validCoordinate(place);
    setSearchOpen(false);
    if (!coordinate) return;
    setSearchPlace(place);
    const region: Region = {
      latitude: coordinate.lat,
      longitude: coordinate.lng,
      latitudeDelta: 0.01,
      longitudeDelta: 0.01,
    };
    // Remember the target so a later marker-driven remount keeps this camera.
    mapRegion.current = region;
    mapRef.current?.animateToRegion(region, 600);
  }

  // Fly the camera to a place's pin (Google-Maps style). No-op if the place isn't
  // on the current map (e.g. a coordinate-less import). Mirrors focusSearchPlace:
  // we store the region so a later marker-driven remount keeps this camera.
  function flyToPlace(placeId: string) {
    const pin = mapPins.find((p) => p.id === placeId);
    if (!pin) return;
    const region: Region = {
      latitude: pin.lat,
      longitude: pin.lng,
      latitudeDelta: 0.01,
      longitudeDelta: 0.01,
    };
    mapRegion.current = region;
    mapRef.current?.animateToRegion(region, 600);
  }

  // Tapped a place row inside the open collection sheet: fly to its pin, drop the
  // list sheet, and open the place sheet over the now-visible map.
  function openPlaceFromCollection(placeId: string) {
    flyToPlace(placeId);
    reopenCollection.current = collectionDetail;
    setCollectionDetail(null);
    if (Platform.OS === "ios") {
      // Wait for the list sheet's dismiss to finish (onDismiss) before presenting.
      pendingSelectId.current = placeId;
    } else {
      setSelected({ id: placeId } as PlaceSummary);
    }
  }

  // Closing the place sheet restores the collection it was opened from.
  function reopenCollectionSheet() {
    if (!reopenCollection.current) return;
    setCollectionDetail(reopenCollection.current);
    reopenCollection.current = null;
  }

  // Coordinate for the always-mounted temporary pin (kept mounted, just toggled via
  // opacity, so we never insert/remove a marker on a live map — that crashes Fabric).
  const searchCoord = searchPlace ? validCoordinate(searchPlace) : null;

  return (
    <View className="flex-1 bg-bg">
      <MapView
        key={mapKey}
        ref={mapRef}
        provider={PROVIDER_DEFAULT}
        style={{ flex: 1 }}
        initialRegion={mapRegion.current}
        onRegionChangeComplete={(region) => {
          mapRegion.current = region;
        }}
      >
        {visiblePins.map((pin) => (
          <Marker
            key={pin.id}
            identifier={pin.id}
            coordinate={{ latitude: pin.lat, longitude: pin.lng }}
            pinColor={pin.isMine ? colors.pin.mine : colors.pin.circle}
            tracksViewChanges={false}
            onPress={() => setSelected(pin)}
          />
        ))}
        {/* Temporary search pin. Always mounted so we never add/remove a marker on a
            live map (that's the Fabric crash). When idle it's parked off-screen at
            (0,0) instead of hidden via opacity — opacity on a native pin is
            unreliable in both directions, so visibility is driven purely by the
            coordinate. tracksViewChanges must stay false or the marker re-renders
            its bitmap every frame and lags the whole map. */}
        <Marker
          key="__search__"
          coordinate={
            searchCoord
              ? { latitude: searchCoord.lat, longitude: searchCoord.lng }
              : { latitude: 0, longitude: 0 }
          }
          pinColor={colors.danger.DEFAULT}
          tracksViewChanges={false}
          onPress={() => searchPlace && setSaveOpen(true)}
        />
      </MapView>

      {/* floating title */}
      <SafeAreaView
        edges={["top"]}
        className="absolute left-0 right-0 top-0"
        pointerEvents="box-none"
      >
        <View className="mx-4 mt-2 flex-row items-center">
          <Pressable
            onPress={() => setSearchOpen(true)}
            className="h-14 flex-1 flex-row items-center rounded-pill bg-surface px-4 shadow-sh-2"
          >
            <Text className="mr-3 font-sans text-3xl text-ink-3">⌕</Text>
            <Text
              className="flex-1 font-sans text-lg font-extrabold text-ink-3"
              numberOfLines={1}
            >
              搜尋餐廳、地點...
            </Text>
          </Pressable>
        </View>
        <View className="mx-4 mt-5 flex-row gap-2">
          {[
            ["all", "全部"],
            ["mine", "我的收藏"],
            ["following", "追蹤中"],
          ].map(([id, label]) => (
            <Pressable
              key={id}
              onPress={() => setFilter(id as "all" | "mine" | "following")}
              className={`h-9 justify-center rounded-pill px-4 shadow-sh-1 ${
                filter === id ? "bg-ink" : "bg-surface"
              }`}
            >
              <Text
                className={`font-sans text-xs font-extrabold ${
                  filter === id ? "text-surface" : "text-ink-2"
                }`}
              >
                {label}
              </Text>
            </Pressable>
          ))}
        </View>
        <View className="absolute right-4 top-36 rounded-md border border-line bg-surface px-3 py-2 shadow-sh-2">
          <View className="flex-row items-center gap-2">
            <View className="h-3 w-3 rounded-full bg-accent" />
            <Text className="font-sans text-[11px] font-bold text-ink-2">我的收藏</Text>
          </View>
          <View className="mt-1 flex-row items-center gap-2">
            <View className="h-3 w-3 rounded-full bg-[#0e7490]" />
            <Text className="font-sans text-[11px] font-bold text-ink-2">追蹤的人</Text>
          </View>
        </View>
      </SafeAreaView>

      <View className="absolute bottom-1 left-0 right-0">
        <Pressable
          onPress={openImport}
          className="absolute bottom-20 right-4 h-12 flex-row items-center justify-center gap-2 rounded-pill bg-accent px-5 shadow-sh-3"
        >
          <Text className="font-sans text-base font-extrabold text-on-accent">↗ 貼連結匯入</Text>
        </Pressable>
        {searchPlace && (
          <View className="mx-3 mb-2 rounded-md bg-surface p-4 shadow-sh-3">
            <View className="flex-row items-start justify-between gap-3">
              <View className="flex-1">
                <Text className="font-sans text-base font-extrabold text-ink" numberOfLines={1}>
                  {searchPlace.name}
                </Text>
                {searchPlace.address && (
                  <Text className="mt-1 font-sans text-sm leading-5 text-ink-3" numberOfLines={2}>
                    {searchPlace.address}
                  </Text>
                )}
              </View>
              <Pressable onPress={() => setSearchPlace(null)} hitSlop={8}>
                <Text className="font-sans text-2xl text-ink-3">×</Text>
              </Pressable>
            </View>
            <Pressable
              onPress={() => setSaveOpen(true)}
              className="mt-3 h-11 flex-row items-center justify-center rounded-pill bg-accent"
            >
              <Text className="font-sans text-base font-extrabold text-on-accent">加入清單</Text>
            </Pressable>
          </View>
        )}
        <View className="mx-3 mb-0 flex-row gap-2">
          <Pressable
            onPress={() => setCollectionsOpen(true)}
            className="flex-1 rounded-lg border border-line bg-surface px-4 py-3 shadow-sh-3"
          >
            <Text className="font-sans text-base font-extrabold text-ink">你的地圖</Text>
            <Text className="mt-0.5 font-sans text-xs font-semibold text-ink-3">
              {visiblePins.length} 個地點 · {collections.length} 個清單
            </Text>
          </Pressable>
        </View>
      </View>

      <PlaceDetailSheet
        placeId={selected?.id ?? null}
        onClose={() => {
          setSelected(null);
          // Android has no onDismiss; restore the list right away (no iOS race).
          if (Platform.OS !== "ios") reopenCollectionSheet();
        }}
        onDismiss={reopenCollectionSheet}
      />
      <MapSearchSheet
        visible={searchOpen}
        onClose={() => setSearchOpen(false)}
        onPick={focusSearchPlace}
      />
      <PlaceSearchModal
        visible={saveOpen}
        collections={collections}
        initialPlace={searchPlace}
        onClose={() => setSaveOpen(false)}
        onSaved={() => {
          setSaveOpen(false);
          setSearchPlace(null);
          void refresh();
        }}
      />
      <CollectionsModal
        visible={collectionsOpen}
        collections={collections}
        feed={feed}
        onClose={() => setCollectionsOpen(false)}
        onDismiss={() => {
          // Collections sheet finished dismissing — now it's safe to present
          // whatever the user tapped (a list detail, or the import flow).
          if (pendingDetail.current) {
            setCollectionDetail(pendingDetail.current);
            pendingDetail.current = null;
          }
          if (pendingImport.current) {
            pendingImport.current = false;
            openImport();
          }
        }}
        onOpenImport={() => {
          setCollectionsOpen(false);
          // Same iOS pageSheet race as onOpenList: presenting the import flow
          // while this sheet is still dismissing drops it. Defer to onDismiss.
          if (Platform.OS === "ios") {
            pendingImport.current = true;
          } else {
            openImport();
          }
        }}
        onOpenList={(id, editable) => {
          setCollectionsOpen(false);
          // iOS drops a pageSheet presented during another's dismiss, so defer
          // until onDismiss fires. Android has no such race (and no onDismiss).
          if (Platform.OS === "ios") {
            pendingDetail.current = { id, editable };
          } else {
            setCollectionDetail({ id, editable });
          }
        }}
      />
      <CollectionDetailModal
        collectionId={collectionDetail?.id ?? null}
        editable={collectionDetail?.editable ?? true}
        onClose={() => setCollectionDetail(null)}
        onChanged={() => void refresh()}
        onOpenPlace={openPlaceFromCollection}
        onDismiss={() => {
          // List sheet finished dismissing — now it's safe to present the place
          // sheet over the revealed map (iOS present-during-dismiss workaround).
          if (pendingSelectId.current) {
            setSelected({ id: pendingSelectId.current } as PlaceSummary);
            pendingSelectId.current = null;
          }
        }}
      />
    </View>
  );
}

function SectionLabel({ zh, en }: { zh: string; en: string }) {
  return (
    <Text className="mb-2 font-sans text-xs font-extrabold uppercase tracking-wide text-ink-3">
      {zh} · {en}
    </Text>
  );
}

function FollowingRow({ item, onPress }: { item: FeedItem; onPress: () => void }) {
  const ownerLabel = item.owner.display_name || item.owner.username;
  return (
    <Pressable onPress={onPress} className="rounded-md bg-surface p-4 shadow-sh-1">
      <View className="flex-row items-center gap-3">
        <Avatar label={ownerLabel} size={36} />
        <View className="flex-1">
          <Text className="font-sans text-base font-extrabold text-ink" numberOfLines={1}>
            {item.collection.name}
          </Text>
          <Text className="mt-0.5 font-sans text-sm text-ink-3" numberOfLines={1}>
            by @{item.owner.username}
          </Text>
        </View>
      </View>
    </Pressable>
  );
}

function CollectionsModal({
  visible,
  collections,
  feed,
  onClose,
  onDismiss,
  onOpenImport,
  onOpenList,
}: {
  visible: boolean;
  collections: Collection[];
  feed: FeedItem[];
  onClose: () => void;
  onDismiss: () => void;
  onOpenImport: () => void;
  onOpenList: (id: string, editable: boolean) => void;
}) {
  return (
    <Modal
      visible={visible}
      animationType="slide"
      presentationStyle="pageSheet"
      onDismiss={onDismiss}
    >
      <SafeAreaView className="flex-1 bg-bg">
        <View className="flex-row items-center justify-between px-4 pb-3 pt-2">
          <View>
            <Text className="font-sans text-2xl font-extrabold text-ink">你的清單</Text>
            <Text className="mt-1 font-sans text-sm text-ink-3">整理想吃、去過與朋友推薦</Text>
          </View>
          <IconButton label="關閉" icon="×" onPress={onClose} />
        </View>

        <FlatList
          data={collections}
          keyExtractor={(item) => item.id}
          contentContainerStyle={{ padding: 16, gap: 10, paddingBottom: 40 }}
          ListHeaderComponent={
            <View>
              <Pressable
                onPress={onOpenImport}
                className="mb-4 rounded-md border border-accent bg-accent-wash p-4"
              >
                <Text className="font-sans text-base font-extrabold text-accent-ink">
                  從連結匯入推薦
                </Text>
                <Text className="mt-1 font-sans text-sm leading-5 text-ink-3">
                  貼上社群或地圖連結，自動建立地點卡片。
                </Text>
              </Pressable>
              <SectionLabel zh="我的清單" en="MY COLLECTIONS" />
            </View>
          }
          ListEmptyComponent={
            <EmptyState title="還沒有清單" body="先匯入連結，或用搜尋手動新增一家店。" />
          }
          renderItem={({ item }) => (
            <CollectionRow collection={item} onPress={() => onOpenList(item.id, true)} />
          )}
          ListFooterComponent={
            feed.length > 0 ? (
              <View className="mt-6 gap-[10px]">
                <SectionLabel zh="追蹤中" en="FOLLOWING" />
                {feed.map((item) => (
                  <FollowingRow
                    key={item.collection.id}
                    item={item}
                    onPress={() => onOpenList(item.collection.id, false)}
                  />
                ))}
              </View>
            ) : null
          }
        />
      </SafeAreaView>
    </Modal>
  );
}
