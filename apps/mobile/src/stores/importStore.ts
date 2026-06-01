import { errorMessage, importApi } from "@tastemap/api-client";
import type {
  ImportCandidate,
  ImportConfirmPayload,
  ImportJob,
  PlaceCandidate,
} from "@tastemap/types";
import { create } from "zustand";

import { useMapStore } from "@/stores/mapStore";

const POLL_INTERVAL_MS = 1500;
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

const isInflight = (job: ImportJob) =>
  job.status === "pending" || job.status === "running";

// Ids with a live polling loop, so resuming jobs (loadJobs) never double-polls one
// that startImport is already watching. Module-level: this is plumbing, not UI state.
const pollingIds = new Set<string>();

/**
 * Import job lifecycle, decoupled from any screen so work keeps running while the
 * user navigates away. Tracks MANY jobs at once: pasting/sharing a second link
 * while the first is still importing (or waiting to be reviewed) just queues
 * another job — nothing is clobbered.
 *
 * `jobs` is the cross-screen queue (newest first). `activeJobId` is the one job
 * currently open in the review view; its `candidates` are loaded on demand.
 * `modalVisible` drives the import sheet; the floating pill derives its own
 * visibility from `jobs` + `indicatorDismissed`. All mounted once in the root layout.
 */
interface ImportState {
  jobs: ImportJob[];
  jobsLoading: boolean;
  activeJobId: string | null;
  candidates: ImportCandidate[];
  candidatesLoading: boolean;
  // Submit-level error for the URL entry box (per-job failures live on the job).
  error: string | null;
  modalVisible: boolean;
  // The user tapped × on the floating pill; cleared when a new import starts.
  indicatorDismissed: boolean;

  openModal: () => void;
  closeModal: () => void;
  loadJobs: () => Promise<void>;
  startImport: (url: string) => Promise<void>;
  openJob: (jobId: string) => Promise<void>;
  backToList: () => void;
  resolveCandidate: (candidateId: string, place: PlaceCandidate) => Promise<boolean>;
  confirm: (payload: ImportConfirmPayload) => Promise<boolean>;
  deleteJob: (jobId: string) => Promise<boolean>;
  dismissIndicator: () => void;
  reset: () => void;
}

export const useImportStore = create<ImportState>((set, get) => {
  // Replace one job in the queue, matched by id (no-op if it was removed).
  const patchJob = (jobId: string, next: ImportJob) =>
    set((s) => ({ jobs: s.jobs.map((j) => (j.id === jobId ? next : j)) }));

  // Poll one job until it reaches a terminal state. Safe to call for any job; it
  // bails immediately if another loop is already watching that id. Shared by
  // startImport (newly submitted) and loadJobs (jobs resumed from the server).
  const pollJob = async (jobId: string, seed: ImportJob) => {
    if (pollingIds.has(jobId)) return;
    pollingIds.add(jobId);
    try {
      let current = seed;
      while (isInflight(current)) {
        await sleep(POLL_INTERVAL_MS);
        current = await importApi.get(jobId);
        patchJob(jobId, current);
      }
    } catch (err) {
      patchJob(jobId, { ...seed, status: "failed", error: errorMessage(err, "匯入失敗") });
    } finally {
      pollingIds.delete(jobId);
    }
    // Refresh so the finished job picks up candidate_count (the single-job poll
    // doesn't carry it) and the canonical terminal state.
    void get().loadJobs();
  };

  return {
    jobs: [],
    jobsLoading: false,
    activeJobId: null,
    candidates: [],
    candidatesLoading: false,
    error: null,
    modalVisible: false,
    indicatorDismissed: false,

    openModal() {
      set({ modalVisible: true });
      void get().loadJobs();
    },
    closeModal() {
      set({ modalVisible: false });
    },

    async loadJobs() {
      set({ jobsLoading: true });
      try {
        const serverJobs = await importApi.list();
        set((s) => {
          const byId = new Map(serverJobs.map((j) => [j.id, j]));
          // A job still being polled locally is fresher than this list snapshot —
          // keep the local copy. Also keep any local job the server hasn't returned.
          for (const local of s.jobs) {
            if (isInflight(local) || !byId.has(local.id)) byId.set(local.id, local);
          }
          const jobs = [...byId.values()].sort((a, b) =>
            b.created_at.localeCompare(a.created_at),
          );
          return { jobs, jobsLoading: false };
        });
        // Resume watching any job still in flight (e.g. left over from a previous
        // session); pollJob de-dupes against loops already running.
        for (const job of get().jobs) {
          if (isInflight(job)) void pollJob(job.id, job);
        }
      } catch {
        set({ jobsLoading: false });
      }
    },

    async startImport(url) {
      set({ error: null, indicatorDismissed: false });
      let job: ImportJob;
      try {
        job = await importApi.create(url);
      } catch (err) {
        set({ error: errorMessage(err, "匯入失敗") });
        return;
      }
      const id = job.id;
      // Prepend; dedupe defensively in case of a retry on the same job.
      set((s) => ({ jobs: [job, ...s.jobs.filter((j) => j.id !== id)] }));
      // Independent polling loop — many can run in parallel without clobbering.
      void pollJob(id, job);
    },

    async openJob(jobId) {
      set({ activeJobId: jobId, candidates: [], candidatesLoading: true, error: null });
      try {
        const candidates = await importApi.candidates(jobId);
        if (get().activeJobId !== jobId) return; // user moved on
        set({ candidates, candidatesLoading: false });
      } catch (err) {
        set({ candidatesLoading: false, error: errorMessage(err, "載入候選地點失敗") });
      }
    },

    backToList() {
      set({ activeJobId: null, candidates: [], error: null });
      void get().loadJobs();
    },

    async resolveCandidate(candidateId, place) {
      const jobId = get().activeJobId;
      if (!jobId) return false;
      try {
        const updated = await importApi.resolveCandidate(jobId, candidateId, place);
        set((s) => ({
          candidates: s.candidates.map((c) => (c.id === updated.id ? updated : c)),
        }));
        return true;
      } catch (err) {
        set({ error: errorMessage(err, "手動配對失敗") });
        return false;
      }
    },

    async confirm(payload) {
      const jobId = get().activeJobId;
      if (!jobId) return false;
      try {
        await importApi.confirm(jobId, payload);
        void useMapStore.getState().fetchMap();
        // Saved into a collection — the import job has done its job. Delete it
        // server-side too, otherwise the next loadJobs() refetches it and it
        // reappears in the queue. Don't fail the confirm if cleanup errors.
        try {
          await importApi.remove(jobId);
        } catch {
          /* best effort — the save already succeeded */
        }
        set((s) => ({
          jobs: s.jobs.filter((j) => j.id !== jobId),
          activeJobId: null,
          candidates: [],
          error: null,
        }));
        return true;
      } catch (err) {
        set({ error: errorMessage(err, "儲存匯入結果失敗") });
        return false;
      }
    },

    async deleteJob(jobId) {
      // Drop it locally first so the list reacts instantly; if the server rejects,
      // reload to put it back.
      set((s) => ({
        jobs: s.jobs.filter((j) => j.id !== jobId),
        ...(s.activeJobId === jobId ? { activeJobId: null, candidates: [] } : {}),
      }));
      try {
        await importApi.remove(jobId);
        return true;
      } catch (err) {
        set({ error: errorMessage(err, "刪除匯入工作失敗") });
        void get().loadJobs();
        return false;
      }
    },

    dismissIndicator() {
      set({ indicatorDismissed: true });
    },

    reset() {
      set({
        jobs: [],
        jobsLoading: false,
        activeJobId: null,
        candidates: [],
        candidatesLoading: false,
        error: null,
        modalVisible: false,
        indicatorDismissed: false,
      });
    },
  };
});
