import { api } from "../api";
import type { BackgroundWorkState } from "./backgroundWork";

export const COMPUTE_POOL_QUERY_KEY = "compute-pool";
export const NIGHT_PREP_QUERY_KEY = "night-prep";

export interface PoolJob {
	jobId: string;
	kind: string;
	kindLabel: string;
	label: string | null;
	// Seconds since the epoch.
	startedAt: number;
}

interface MachineFacts {
	hardware: string | null;
	encoders: string[];
	cpu: string | null;
	gpu: string | null;
	cpuCount: number | null;
	benchmark: string | null;
	benchmarkError: string | null;
	benchmarkedAt: string | null;
}

export interface PoolServer extends MachineFacts {
	load: number | null;
	benchmarking: boolean;
}

export interface PoolWorker extends MachineFacts {
	id: number;
	name: string;
	enabled: boolean;
	online: boolean;
	available: boolean;
	idle: boolean | null;
	// Whether the machine takes background jobs now, which it does while it reports itself idle.
	takesBackground: boolean;
	benchmarking: boolean;
	address: string | null;
	version: string | null;
	pairedAt: string | null;
	lastSeenAt: string | null;
	jobs: PoolJob[];
}

export interface PoolOverview {
	relayOnline: boolean;
	background: BackgroundWorkState;
	linkPort: number;
	server: PoolServer;
	workers: PoolWorker[];
}

export interface PairingCode {
	code: string;
	expiresAt: string;
	linkPort: number;
}

export interface NightPrepCopy {
	fileId: number;
	fileName: string;
	status: "ready" | "failed";
	sizeBytes: number | null;
	height: number | null;
	videoBitrate: number | null;
	machine: string | null;
	error: string | null;
	seconds: number | null;
	createdAt: string | null;
	lastUsedAt: string | null;
}

export interface NightPrepStatus {
	enabled: boolean;
	maxBytes: number;
	background: BackgroundWorkState;
	ready: number;
	failed: number;
	usedBytes: number;
	played: number;
	measured: number;
	copies: NightPrepCopy[];
	inProgress: { fileId: number; fraction: number }[];
	lastRun: { timestamp: string; status: string; durationMs: number } | null;
}

export interface NightPrepUpdate {
	enabled?: boolean;
	maxGb?: number;
}

export async function getPoolOverview(): Promise<PoolOverview> {
	return (await api.get("/compute-pool")).data;
}

export async function createPairingCode(): Promise<PairingCode> {
	return (await api.post("/compute-pool/pairing-code")).data;
}

export async function updateWorker(
	workerId: number,
	change: { name?: string; enabled?: boolean },
): Promise<PoolWorker> {
	return (await api.patch(`/compute-pool/workers/${workerId}`, change)).data;
}

export async function removeWorker(workerId: number): Promise<void> {
	await api.delete(`/compute-pool/workers/${workerId}`);
}

export async function benchmarkWorker(workerId: number): Promise<void> {
	await api.post(`/compute-pool/workers/${workerId}/benchmark`);
}

export async function benchmarkServer(): Promise<void> {
	await api.post("/compute-pool/server/benchmark");
}

export async function getNightPrep(): Promise<NightPrepStatus> {
	return (await api.get("/compute-pool/night-prep")).data;
}

export interface NightPrepSettingsSaved {
	enabled: boolean;
	maxBytes: number;
}

export async function saveNightPrep(
	change: NightPrepUpdate,
): Promise<NightPrepSettingsSaved> {
	return (await api.put("/compute-pool/night-prep", change)).data;
}

export async function removeNightPrepCopies(): Promise<{ removed: number }> {
	return (await api.delete("/compute-pool/night-prep/copies")).data;
}

// The address workers reach the server at, from the address the page was opened with. A
// browser gives an IPv6 hostname with its brackets already, other callers may give it bare.
export function serverAddress(hostname: string, linkPort: number): string {
	const bare = hostname.replace(/^\[(.*)\]$/, "$1");
	const host = bare.includes(":") ? `[${bare}]` : bare;
	return linkPort === 8790 ? host : `${host}:${linkPort}`;
}

// The commands that add a machine, run in the folder holding docker-compose.worker.yml.
export function workerCommands(
	address: string,
	code: string,
	gpu: "none" | "nvidia" | "intel-amd",
): string[] {
	const files = ["-f docker-compose.worker.yml"];
	if (gpu === "nvidia") files.push("-f docker-compose.worker.gpu-nvidia.yml");
	if (gpu === "intel-amd")
		files.push("-f docker-compose.worker.gpu-intel-amd.yml");
	const compose = `docker compose ${files.join(" ")}`;
	return [
		`${compose} run --rm worker pair ${address} ${code}`,
		`${compose} up -d`,
	];
}
