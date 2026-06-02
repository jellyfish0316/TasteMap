import { Ionicons } from "@expo/vector-icons";
import { collectionApi } from "@tastemap/api-client";
import { colors } from "@tastemap/tokens";
import type { Collection, ImportCandidate, ImportJob, PlaceCandidate } from "@tastemap/types";
import { useEffect, useState } from "react";
import { ActivityIndicator, Alert, FlatList, Modal, Pressable, Switch, Text, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { CandidateSearchModal } from "@/components/PlaceSearchModal";
import { Badge, EmptyState, Field, IconButton, PrimaryButton } from "@/components/mobileUi";
import { useImportStore } from "@/stores/importStore";

/**
 * Global import sheet, mounted once in the root layout. Two views share it:
 *
 *   • List view  — paste a link to queue an import, and see every job (importing /
 *     ready to review / failed). Pasting another link never clobbers a job that's
 *     still in flight or waiting to be reviewed.
 *   • Review view — opened by tapping a finished job; pick the places to save.
 *
 * Lifecycle + the job queue live in `useImportStore`, so work keeps running (and
 * the floating pill stays) even after the user closes this sheet.
 */
export function ImportFlowModal() {
  const modalVisible = useImportStore((s) => s.modalVisible);
  const activeJobId = useImportStore((s) => s.activeJobId);

  return (
    <Modal visible={modalVisible} animationType="slide" presentationStyle="pageSheet">
      <SafeAreaView className="flex-1 bg-bg">
        {activeJobId ? <ReviewView key={activeJobId} /> : <JobListView />}
      </SafeAreaView>
    </Modal>
  );
}

// Confirm before discarding a job — deletion drops its candidates and can't be undone.
function confirmDelete(onConfirm: () => void) {
  Alert.alert("刪除這個匯入工作?", "結果和候選地點都會被移除,無法復原。", [
    { text: "取消", style: "cancel" },
    { text: "刪除", style: "destructive", onPress: onConfirm },
  ]);
}

// --- list view: queue a link + see all jobs -------------------------------- //

function JobListView() {
  const jobs = useImportStore((s) => s.jobs);
  const jobsLoading = useImportStore((s) => s.jobsLoading);
  const error = useImportStore((s) => s.error);
  const startImport = useImportStore((s) => s.startImport);
  const openJob = useImportStore((s) => s.openJob);
  const loadJobs = useImportStore((s) => s.loadJobs);
  const deleteJob = useImportStore((s) => s.deleteJob);
  const closeModal = useImportStore((s) => s.closeModal);

  const [url, setUrl] = useState("");

  function onSubmit() {
    const value = url.trim();
    if (!value) return;
    // Fire and forget — the store queues + polls in the background.
    void startImport(value);
    setUrl("");
  }

  return (
    <>
      <View className="flex-row items-center justify-between px-4 pb-3 pt-2">
        <View className="flex-1 pr-3">
          <Text className="font-sans text-2xl font-extrabold text-ink">匯入推薦</Text>
          <Text className="mt-1 font-sans text-sm text-ink-3">
            貼上連結就會在背景處理,你可以接著貼下一個
          </Text>
        </View>
        <IconButton label="關閉" icon="×" onPress={closeModal} />
      </View>

      <FlatList
        data={jobs}
        keyExtractor={(item) => item.id}
        onRefresh={loadJobs}
        refreshing={jobsLoading}
        contentContainerStyle={{ padding: 16, gap: 10, paddingBottom: 40 }}
        ListHeaderComponent={
          <View className="mb-1 gap-4">
            <View className="rounded-md bg-surface p-4 shadow-sh-1">
              <Text className="mb-3 font-sans text-xs font-extrabold uppercase text-ink-3">
                Source URL
              </Text>
              <Field
                value={url}
                onChangeText={setUrl}
                autoCapitalize="none"
                autoCorrect={false}
                placeholder="https://instagram.com/reel/..."
                onSubmitEditing={onSubmit}
                returnKeyType="go"
              />
              <View className="mt-4">
                <PrimaryButton label="開始匯入" onPress={onSubmit} disabled={!url.trim()} />
              </View>
              {error && <Text className="mt-3 font-sans text-sm text-danger">{error}</Text>}
            </View>
            {jobs.length > 0 && (
              <Text className="font-sans text-xs font-extrabold uppercase text-ink-3">
                匯入工作
              </Text>
            )}
          </View>
        }
        ListEmptyComponent={
          <EmptyState
            title="還沒有匯入工作"
            body="支援 Instagram、YouTube、Threads、X 與 Google Maps。匯入會在背景處理,你可以先去逛其他頁面。"
          />
        }
        renderItem={({ item }) => (
          <JobRow
            job={item}
            onOpen={() => void openJob(item.id)}
            onDelete={() => confirmDelete(() => void deleteJob(item.id))}
          />
        )}
      />
    </>
  );
}

function JobRow({
  job,
  onOpen,
  onDelete,
}: {
  job: ImportJob;
  onOpen: () => void;
  onDelete: () => void;
}) {
  const working = job.status === "pending" || job.status === "running";
  const ready = job.status === "succeeded";
  const failed = job.status === "failed";

  const label = job.platform ? job.platform.toUpperCase() : "連結";
  const subtitle = failed
    ? (job.error ?? "匯入失敗")
    : ready
      ? `找到 ${job.candidate_count ?? 0} 個地點`
      : job.status === "running"
        ? "正在解析連結…"
        : "排隊中…";

  return (
    <Pressable
      onPress={ready ? onOpen : undefined}
      disabled={!ready}
      className="rounded-md bg-surface p-4 shadow-sh-1"
    >
      <View className="flex-row items-start justify-between gap-3">
        <View className="flex-1">
          <Text className="font-sans text-base font-extrabold text-ink">{label}</Text>
          <Text className="mt-0.5 font-sans text-xs text-ink-3" numberOfLines={1}>
            {job.url}
          </Text>
          <Text
            className={`mt-1 font-sans text-sm leading-5 ${failed ? "text-danger" : "text-ink-3"}`}
          >
            {subtitle}
          </Text>
        </View>
        {working ? (
          <View className="flex-row items-center gap-2">
            <ActivityIndicator />
            <Badge tone="warn">{job.status === "running" ? "處理中" : "排隊中"}</Badge>
          </View>
        ) : ready ? (
          <Badge tone="ok">待查看</Badge>
        ) : (
          <Badge tone="danger">失敗</Badge>
        )}
      </View>
      <View className="mt-3 flex-row items-center justify-between">
        <Pressable onPress={onDelete} hitSlop={8}>
          <Text className="font-sans text-sm font-bold text-danger">刪除</Text>
        </Pressable>
        {ready && (
          <Text className="font-sans text-sm font-extrabold text-accent-ink">查看結果 →</Text>
        )}
      </View>
    </Pressable>
  );
}

// --- review view: pick places to save -------------------------------------- //

function ReviewView() {
  const job = useImportStore((s) => s.jobs.find((j) => j.id === s.activeJobId));
  const candidates = useImportStore((s) => s.candidates);
  const candidatesLoading = useImportStore((s) => s.candidatesLoading);
  const error = useImportStore((s) => s.error);
  const resolveCandidate = useImportStore((s) => s.resolveCandidate);
  const confirm = useImportStore((s) => s.confirm);
  const backToList = useImportStore((s) => s.backToList);
  const deleteJob = useImportStore((s) => s.deleteJob);
  const activeJobId = useImportStore((s) => s.activeJobId);

  const [collections, setCollections] = useState<Collection[]>([]);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [collectionId, setCollectionId] = useState<string | null>(null);
  const [newListName, setNewListName] = useState("");
  const [newListPublic, setNewListPublic] = useState(false);
  const [busy, setBusy] = useState(false);
  const [resolving, setResolving] = useState<ImportCandidate | null>(null);

  const matched = candidates.filter((c) => c.match_status === "matched");
  const canConfirm = selectedIds.size > 0 && (!!collectionId || !!newListName.trim());

  // Load collections (save destinations) once.
  useEffect(() => {
    void collectionApi
      .list()
      .then(setCollections)
      .catch(() => setCollections([]));
  }, []);

  // When results arrive, preselect matched candidates + seed the new-list name.
  useEffect(() => {
    if (candidatesLoading) return;
    setSelectedIds(
      new Set(
        candidates.filter((c) => c.selected && c.match_status === "matched").map((c) => c.id),
      ),
    );
    setNewListName(job?.suggested_collection_name ?? "");
    setCollectionId(null);
  }, [candidatesLoading]); // eslint-disable-line react-hooks/exhaustive-deps

  function toggle(candidate: ImportCandidate) {
    if (candidate.match_status !== "matched") return;
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(candidate.id)) next.delete(candidate.id);
      else next.add(candidate.id);
      return next;
    });
  }

  async function onResolve(place: PlaceCandidate) {
    if (!resolving) return;
    const ok = await resolveCandidate(resolving.id, place);
    if (ok) {
      const id = resolving.id;
      setSelectedIds((prev) => new Set(prev).add(id));
      setResolving(null);
    }
  }

  // Resolve straight to a backend-ranked option (no search modal needed).
  async function onResolveOption(candidate: ImportCandidate, place: PlaceCandidate) {
    const ok = await resolveCandidate(candidate.id, place);
    if (ok) setSelectedIds((prev) => new Set(prev).add(candidate.id));
  }

  async function onConfirm() {
    setBusy(true);
    const ok = await confirm({
      collection_id: collectionId ?? undefined,
      new_collection_name: collectionId ? undefined : newListName.trim(),
      is_public: collectionId ? undefined : newListPublic,
      candidate_ids: [...selectedIds],
    });
    setBusy(false);
    // On success the store clears activeJobId and we drop back to the list.
  }

  return (
    <>
      <View className="flex-row items-center justify-between px-4 pb-3 pt-2">
        <IconButton label="返回清單" icon="‹" onPress={backToList} />
        <View className="flex-1 px-3">
          <Text className="font-sans text-2xl font-extrabold text-ink">挑選地點</Text>
          <Text className="mt-1 font-sans text-sm text-ink-3" numberOfLines={1}>
            {job?.platform ? `${job.platform} · ` : ""}
            {job?.url}
          </Text>
        </View>
        <IconButton
          label="刪除"
          icon={<Ionicons name="trash-outline" size={20} color={colors.danger.DEFAULT} />}
          variant="danger"
          onPress={() =>
            activeJobId && confirmDelete(() => void deleteJob(activeJobId))
          }
        />
      </View>

      {candidatesLoading ? (
        <View className="flex-1 items-center justify-center">
          <ActivityIndicator />
        </View>
      ) : (
        <FlatList
          data={candidates}
          keyExtractor={(item) => item.id}
          contentContainerStyle={{ padding: 16, gap: 10, paddingBottom: 40 }}
          ListHeaderComponent={
            <View className="gap-3">
              <View className="rounded-md bg-surface p-4 shadow-sh-1">
                <View className="flex-row items-center justify-between">
                  <Text className="font-sans text-base font-extrabold text-ink">
                    找到 {candidates.length} 個候選地點
                  </Text>
                  <Badge tone="ok">{matched.length} 可儲存</Badge>
                </View>
                <Text className="mt-1 font-sans text-sm leading-5 text-ink-3">
                  沒配對成功的地點先保留在這裡,之後可以再做手動配對。
                </Text>
              </View>

              <View className="gap-3 rounded-md bg-surface p-4 shadow-sh-1">
                <Text className="font-sans text-xs font-extrabold uppercase text-ink-3">
                  儲存到
                </Text>
                <View className="flex-row flex-wrap gap-2">
                  {collections.map((collection) => (
                    <Pressable
                      key={collection.id}
                      onPress={() => {
                        setCollectionId(collection.id);
                        setNewListName("");
                      }}
                      className={`rounded-pill px-3 py-2 ${
                        collectionId === collection.id ? "bg-accent" : "bg-surface-3"
                      }`}
                    >
                      <Text
                        className={`font-sans text-sm font-bold ${
                          collectionId === collection.id ? "text-on-accent" : "text-ink-2"
                        }`}
                      >
                        {collection.name}
                      </Text>
                    </Pressable>
                  ))}
                </View>
                <Field
                  value={newListName}
                  onChangeText={(text) => {
                    setNewListName(text);
                    if (text.trim()) setCollectionId(null);
                  }}
                  placeholder="或建立新清單"
                />
                {!!newListName.trim() && (
                  <View className="flex-row items-center justify-between">
                    <Text className="font-sans text-sm font-bold text-ink-2">公開清單</Text>
                    <Switch value={newListPublic} onValueChange={setNewListPublic} />
                  </View>
                )}
                {error && <Text className="font-sans text-sm text-danger">{error}</Text>}
                <PrimaryButton
                  label={`儲存 ${selectedIds.size} 個地點`}
                  onPress={onConfirm}
                  busy={busy}
                  disabled={!canConfirm}
                />
              </View>
            </View>
          }
          ListEmptyComponent={
            <EmptyState title="沒有可儲存的候選地點" body="這個來源沒有解析到店家。" />
          }
          renderItem={({ item }) => {
            const disabled = item.match_status !== "matched";
            const selected = selectedIds.has(item.id);
            const options = (item.match_options ?? []) as unknown as PlaceCandidate[];
            const hasOptions = item.match_status === "needs_review" && options.length > 0;
            return (
              <Pressable
                onPress={() => toggle(item)}
                disabled={disabled}
                className="rounded-md bg-surface p-4 shadow-sh-1"
                style={{ opacity: disabled ? 0.58 : 1 }}
              >
                <View className="flex-row items-start justify-between gap-3">
                  <View className="flex-1">
                    <Text className="font-sans text-base font-extrabold text-ink">
                      {item.name}
                    </Text>
                    <Text className="mt-1 font-sans text-sm leading-5 text-ink-3">
                      {item.summary || item.region_hint || item.address_hint || "沒有摘要"}
                    </Text>
                  </View>
                  <Badge
                    tone={
                      item.match_status === "matched"
                        ? selected
                          ? "accent"
                          : "ok"
                        : item.match_status === "needs_review"
                          ? "warn"
                          : "danger"
                    }
                  >
                    {item.match_status === "matched"
                      ? selected
                        ? "已選"
                        : "可存"
                      : item.match_status === "needs_review"
                        ? "待確認"
                        : "未配對"}
                  </Badge>
                </View>
                {item.dishes.length > 0 && (
                  <View className="mt-3 flex-row flex-wrap gap-2">
                    {item.dishes.map((dish) => (
                      <Badge key={dish}>{dish}</Badge>
                    ))}
                  </View>
                )}
                {hasOptions && (
                  <View className="mt-3 gap-2">
                    <Text className="font-sans text-xs font-extrabold uppercase text-ink-3">
                      是哪一間?
                    </Text>
                    {options.map((opt) => (
                      <Pressable
                        key={opt.google_place_id}
                        onPress={() => void onResolveOption(item, opt)}
                        className="rounded-md border border-line-2 bg-surface-2 p-3"
                      >
                        <Text className="font-sans text-sm font-extrabold text-ink">
                          {opt.name}
                        </Text>
                        {!!opt.address && (
                          <Text className="mt-0.5 font-sans text-xs text-ink-3">{opt.address}</Text>
                        )}
                        {opt.rating != null && (
                          <Text className="mt-0.5 font-sans text-xs text-ink-3">
                            ★ {opt.rating} · {opt.user_rating_count ?? 0}
                          </Text>
                        )}
                      </Pressable>
                    ))}
                  </View>
                )}
                {item.match_status !== "matched" && (
                  <Pressable
                    onPress={() => setResolving(item)}
                    className="mt-3 h-10 items-center justify-center rounded-md border border-line-2 bg-surface-2"
                  >
                    <Text className="font-sans text-sm font-extrabold text-accent-ink">
                      {hasOptions ? "都不是,手動搜尋" : "手動搜尋配對"}
                    </Text>
                  </Pressable>
                )}
              </Pressable>
            );
          }}
        />
      )}

      <CandidateSearchModal
        visible={!!resolving}
        title={resolving ? `配對:${resolving.name}` : "手動配對"}
        onClose={() => setResolving(null)}
        onPick={onResolve}
      />
    </>
  );
}
