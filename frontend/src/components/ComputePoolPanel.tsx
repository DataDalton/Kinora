"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	Check,
	Copy,
	Cpu,
	Gauge,
	Loader2,
	Plus,
	Server,
	Trash2,
	X,
} from "lucide-react";
import BackgroundWorkStatus from "@/components/BackgroundWorkStatus";
import ConfirmModal from "@/components/ConfirmModal";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { apiErrorMessage } from "@/lib/apiError";
import {
	benchmarkServer,
	benchmarkWorker,
	COMPUTE_POOL_QUERY_KEY,
	createPairingCode,
	getPoolOverview,
	removeWorker,
	serverAddress,
	updateWorker,
	workerCommands,
	type PairingCode,
	type PoolJob,
	type PoolServer,
	type PoolWorker,
} from "@/lib/api/computePool";

type GpuChoice = "none" | "nvidia" | "intel-amd";

// How often the machine list refreshes while the section is open.
const REFRESH_MS = 5_000;

const FIELD_CLASS =
	"w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50";
const PRIMARY_BUTTON =
	"px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:bg-primary/90 transition flex items-center gap-2 cursor-pointer disabled:cursor-not-allowed";
const SECONDARY_BUTTON =
	"px-4 py-2 bg-secondary text-secondary-foreground rounded-lg hover:bg-secondary/80 transition flex items-center gap-2 cursor-pointer disabled:cursor-not-allowed";

const GPU_OPTIONS: SelectOption<GpuChoice>[] = [
	{ value: "none", label: "No GPU, convert on the CPU" },
	{ value: "nvidia", label: "NVIDIA GPU" },
	{ value: "intel-amd", label: "Intel or AMD GPU, Linux only" },
];

const WORKER_FILE_URL =
	"https://raw.githubusercontent.com/DataDalton/Kinora/main/docker-compose.worker.yml";

export function workerState(worker: PoolWorker): string {
	if (!worker.online) return "Offline";
	if (worker.benchmarking) return "Measuring its speed";
	if (!worker.enabled) return "Online, turned off";
	if (worker.jobs.length) return "Working";
	return worker.takesBackground
		? "Online, ready"
		: "Online, in use, so it takes live conversions only";
}

function jobLine(job: PoolJob): string {
	const minutes = Math.max(
		0,
		Math.round((Date.now() / 1000 - job.startedAt) / 60),
	);
	const what = job.label ? `${job.kindLabel}, ${job.label}` : job.kindLabel;
	return `${what}, for ${minutes} min`;
}

function MachineFacts({ machine }: { machine: PoolServer | PoolWorker }) {
	return (
		<dl className="grid grid-cols-2 gap-2 text-sm max-w-md">
			<dt className="text-muted-foreground">Hardware</dt>
			<dd>{machine.hardware ?? "Not reported yet"}</dd>
			{machine.gpu && (
				<>
					<dt className="text-muted-foreground">GPU</dt>
					<dd>{machine.gpu}</dd>
				</>
			)}
			{machine.cpu && (
				<>
					<dt className="text-muted-foreground">CPU</dt>
					<dd>
						{machine.cpu}
						{machine.cpuCount
							? `, ${machine.cpuCount} threads`
							: ""}
					</dd>
				</>
			)}
			<dt className="text-muted-foreground">Measured speed</dt>
			<dd>
				{machine.benchmark ??
					machine.benchmarkError ??
					"Not measured yet"}
			</dd>
			{machine.benchmarkedAt && (
				<>
					<dt className="text-muted-foreground">Measured</dt>
					<dd>{new Date(machine.benchmarkedAt).toLocaleString()}</dd>
				</>
			)}
		</dl>
	);
}

function CopyButton({ text, label }: { text: string; label: string }) {
	const [copied, setCopied] = useState(false);
	return (
		<button
			type="button"
			aria-label={label}
			onClick={async () => {
				try {
					await navigator.clipboard.writeText(text);
					setCopied(true);
					setTimeout(() => setCopied(false), 2000);
				} catch {
					setCopied(false);
				}
			}}
			className="p-2 rounded-lg hover:bg-muted transition cursor-pointer"
		>
			{copied ? (
				<Check className="w-4 h-4" />
			) : (
				<Copy className="w-4 h-4" />
			)}
		</button>
	);
}

function AddMachineDialog({
	pairing,
	onClose,
}: {
	pairing: PairingCode;
	onClose: () => void;
}) {
	const [gpu, setGpu] = useState<GpuChoice>("none");
	const backdropProps = useModalDismiss({
		onClose,
		closeOnOutsideClick: true,
	});
	const address = serverAddress(window.location.hostname, pairing.linkPort);
	const commands = workerCommands(address, pairing.code, gpu);
	return (
		<div
			className="fixed inset-0 backdrop-blur-sm bg-background/50 z-[60] flex items-center justify-center p-4"
			{...backdropProps}
		>
			<div
				role="dialog"
				aria-modal="true"
				aria-label="Add a machine"
				className="bg-background rounded-lg max-w-2xl w-full border border-border shadow-2xl p-6 max-h-[90vh] overflow-y-auto"
			>
				<div className="flex items-center justify-between mb-4">
					<h2 className="text-xl font-bold">Add a machine</h2>
					<button
						type="button"
						aria-label="Close"
						onClick={onClose}
						className="p-2 rounded-lg hover:bg-muted transition cursor-pointer"
					>
						<X className="w-4 h-4" />
					</button>
				</div>
				<p className="text-sm text-muted-foreground mb-3">
					Pairing code, valid until{" "}
					{new Date(pairing.expiresAt).toLocaleTimeString()} and for
					one machine
				</p>
				<p className="text-2xl font-mono font-bold mb-4">
					{pairing.code}
				</p>
				<ol className="space-y-3 text-sm list-disc pl-5">
					<li>
						On the other machine, install Docker and put{" "}
						<span className="font-mono">
							docker-compose.worker.yml
						</span>{" "}
						in an empty folder. Copy it from the Kinora folder on
						this server, or download it from{" "}
						<span className="font-mono break-all">
							{WORKER_FILE_URL}
						</span>
						. With a GPU, copy its add-on file next to it too.
					</li>
					<li>
						<div className="mb-2">The machine&apos;s GPU</div>
						<div className="w-72">
							<SelectDropdown
								value={gpu}
								options={GPU_OPTIONS}
								onChange={setGpu}
								ariaLabel="GPU of the new machine"
								className={FIELD_CLASS}
							/>
						</div>
					</li>
					<li>
						Run these in that folder. The first pairs the machine
						with this code, the second starts it.
						{commands.map((command) => (
							<div
								key={command}
								className="flex items-center justify-between gap-2 mt-2 bg-muted rounded-lg p-3"
							>
								<code className="font-mono text-xs break-all">
									{command}
								</code>
								<CopyButton
									text={command}
									label="Copy command"
								/>
							</div>
						))}
					</li>
					<li>
						The machine shows up here once it connects, and measures
						its speed before it takes work. It connects out to port{" "}
						{pairing.linkPort} of this server, so nothing has to be
						opened on it.
					</li>
				</ol>
			</div>
		</div>
	);
}

function WorkerCard({
	worker,
	canEdit,
	onChanged,
	onRemove,
}: {
	worker: PoolWorker;
	canEdit: boolean;
	onChanged: () => void;
	onRemove: (worker: PoolWorker) => void;
}) {
	const [error, setError] = useState<string | null>(null);
	const change = useMutation({
		mutationFn: (body: { enabled?: boolean }) =>
			updateWorker(worker.id, body),
		onSuccess: () => {
			setError(null);
			onChanged();
		},
		onError: (err: unknown) =>
			setError(apiErrorMessage(err, "The machine could not be changed")),
	});
	const measure = useMutation({
		mutationFn: () => benchmarkWorker(worker.id),
		onSuccess: onChanged,
		onError: (err: unknown) =>
			setError(apiErrorMessage(err, "The measurement could not start")),
	});

	return (
		<div className="mb-4 p-4 bg-accent/50 rounded-lg border border-border">
			<div className="flex items-center justify-between gap-6 mb-3">
				<div className="min-w-0">
					<h4 className="font-semibold flex items-center gap-2">
						<Cpu className="w-4 h-4" />
						{worker.name}
					</h4>
					<p className="text-sm text-muted-foreground">
						{workerState(worker)}
						{worker.address ? `, ${worker.address}` : ""}
					</p>
				</div>
				<button
					type="button"
					role="switch"
					aria-checked={worker.enabled}
					aria-label={`Use ${worker.name}`}
					disabled={!canEdit || change.isPending}
					onClick={() => change.mutate({ enabled: !worker.enabled })}
					className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors cursor-pointer disabled:cursor-not-allowed ${
						worker.enabled ? "bg-primary" : "bg-muted"
					}`}
				>
					<span
						className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
							worker.enabled ? "translate-x-6" : "translate-x-1"
						}`}
					/>
				</button>
			</div>
			<MachineFacts machine={worker} />
			<div className="mt-3">
				<div className="text-sm font-medium mb-1">Current jobs</div>
				{worker.jobs.length ? (
					<ul className="text-sm space-y-1">
						{worker.jobs.map((job) => (
							<li key={job.jobId}>{jobLine(job)}</li>
						))}
					</ul>
				) : (
					<p className="text-sm text-muted-foreground">None</p>
				)}
			</div>
			{canEdit && (
				<div className="flex flex-wrap items-end gap-2 mt-3">
					<button
						onClick={() => measure.mutate()}
						disabled={
							!worker.online ||
							worker.benchmarking ||
							measure.isPending
						}
						className={SECONDARY_BUTTON}
					>
						<Gauge className="w-4 h-4" />
						Measure again
					</button>
					<button
						onClick={() => onRemove(worker)}
						className={SECONDARY_BUTTON}
					>
						<Trash2 className="w-4 h-4" />
						Remove
					</button>
				</div>
			)}
			{error && <p className="text-sm text-destructive mt-2">{error}</p>}
		</div>
	);
}

// The machines of the compute pool, the main server first.
export default function ComputePoolPanel({ canEdit }: { canEdit: boolean }) {
	const queryClient = useQueryClient();
	const queryKey = [COMPUTE_POOL_QUERY_KEY];
	const [pairing, setPairing] = useState<PairingCode | null>(null);
	const [removing, setRemoving] = useState<PoolWorker | null>(null);
	const [error, setError] = useState<string | null>(null);
	const { data, isPending, isError } = useQuery({
		queryKey,
		queryFn: getPoolOverview,
		refetchInterval: REFRESH_MS,
		retry: false,
	});
	const refresh = () => queryClient.invalidateQueries({ queryKey });

	const addMachine = useMutation({
		mutationFn: createPairingCode,
		onSuccess: (code) => {
			setError(null);
			setPairing(code);
		},
		onError: (err: unknown) =>
			setError(apiErrorMessage(err, "A pairing code could not be made")),
	});
	const measureServer = useMutation({
		mutationFn: benchmarkServer,
		onSuccess: refresh,
		onError: (err: unknown) =>
			setError(apiErrorMessage(err, "The measurement could not start")),
	});
	const remove = useMutation({
		mutationFn: (worker: PoolWorker) => removeWorker(worker.id),
		onSuccess: () => {
			setRemoving(null);
			refresh();
		},
		onError: (err: unknown) => {
			setRemoving(null);
			setError(apiErrorMessage(err, "The machine could not be removed"));
		},
	});

	if (isError)
		return (
			<p className="text-sm text-muted-foreground">
				The compute pool needs the settings permission.
			</p>
		);

	return (
		<div>
			<div className="mb-4 p-4 bg-accent/50 rounded-lg border border-border">
				<div className="flex items-center justify-between gap-6 mb-1">
					<h3 className="font-semibold flex items-center gap-2">
						<Server className="w-4 h-4" />
						Compute pool
					</h3>
					{canEdit && (
						<button
							onClick={() => addMachine.mutate()}
							disabled={addMachine.isPending}
							className={PRIMARY_BUTTON}
						>
							{addMachine.isPending ? (
								<Loader2 className="w-4 h-4 animate-spin" />
							) : (
								<Plus className="w-4 h-4" />
							)}
							Add machine
						</button>
					)}
				</div>
				<p className="text-sm text-muted-foreground mb-3">
					Your own other machines can take live conversions, prepared
					copies, thumbnails, intro and credits detection, music
					analysis, device downloads and clips. Each job goes to the
					fastest machine that is free, and a machine that drops out
					mid-stream hands the stream back to this server, which
					continues where it stopped. A machine takes live conversions
					whenever it is on, and background work only while nobody is
					using it. Machines need no access to the library.
				</p>
				{data && !data.relayOnline && (
					<p className="text-sm text-destructive mb-3">
						The pool service of this server is not running, so every
						job stays on this server. Start the pool container with
						the same compose files as the rest of Kinora.
					</p>
				)}
				{isPending || !data ? (
					<Loader2 className="w-5 h-5 animate-spin text-primary" />
				) : (
					<>
						<h4 className="font-semibold mb-1">This server</h4>
						<p className="text-sm text-muted-foreground mb-2">
							{data.server.benchmarking
								? "Measuring its speed"
								: data.server.load
									? `Converting ${data.server.load} ${data.server.load === 1 ? "stream" : "streams"} for viewers`
									: "No conversions for viewers right now"}
						</p>
						<div className="mb-2">
							<BackgroundWorkStatus state={data.background} />
						</div>
						<MachineFacts machine={data.server} />
						{canEdit && (
							<button
								onClick={() => measureServer.mutate()}
								disabled={
									data.server.benchmarking ||
									measureServer.isPending
								}
								className={`${SECONDARY_BUTTON} mt-3`}
							>
								<Gauge className="w-4 h-4" />
								Measure again
							</button>
						)}
					</>
				)}
				{error && (
					<p className="text-sm text-destructive mt-2">{error}</p>
				)}
			</div>
			{data?.workers.length === 0 && (
				<p className="text-sm text-muted-foreground mb-4">
					No machines are paired yet.
				</p>
			)}
			{data?.workers.map((worker) => (
				<WorkerCard
					key={worker.id}
					worker={worker}
					canEdit={canEdit}
					onChanged={refresh}
					onRemove={setRemoving}
				/>
			))}
			{pairing && (
				<AddMachineDialog
					pairing={pairing}
					onClose={() => {
						setPairing(null);
						refresh();
					}}
				/>
			)}
			<ConfirmModal
				isOpen={removing !== null}
				title="Remove machine"
				message={`${removing?.name ?? "This machine"} stops taking work and forgets this server. Pair it again with a new code to add it back.`}
				confirmText="Remove"
				variant="danger"
				onConfirm={() => removing && remove.mutate(removing)}
				onCancel={() => setRemoving(null)}
			/>
		</div>
	);
}
