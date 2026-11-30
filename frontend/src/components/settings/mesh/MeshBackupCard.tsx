"use client";

import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	Archive,
	Download,
	Eye,
	FolderOpen,
	KeyRound,
	Loader2,
	Lock,
	RotateCcw,
	Save,
	Server,
	Trash2,
	Upload,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast/ToastProvider";
import ConfirmModal from "@/components/ConfirmModal";
import SelectDropdown from "@/components/SelectDropdown";
import FilePicker from "@/components/FilePicker";
import {
	MeshBackupImport,
	MeshBackupMade,
	MeshBackupSettings,
	MeshBackupState,
	MeshRestorePreview,
	MeshRestoreResult,
	MeshRestoreRow,
	MeshRestoreSource,
} from "@/types/mesh";
import {
	MESH_QUERY_KEY,
	MESH_REFRESH_MS,
	CardHeader,
	SpacePreset,
	SpacePresetPicker,
	SwitchRow,
	cardClass,
	errorDetail,
	inputClass,
	smallButtonClass,
} from "./meshUtils";
import { formatBytes, relativeTime } from "@/lib/format";

export const BACKUP_QUERY_KEY = [...MESH_QUERY_KEY, "backup"];

const actionButtonClass =
	"flex items-center gap-2 px-4 py-2 bg-muted rounded-lg hover:bg-muted/80 disabled:opacity-50 transition cursor-pointer";

interface BackupSwitch {
	key: "backup_store" | "backup_hold" | "backup_include_key";
	label: string;
	summary: string;
	description: string;
	icon: LucideIcon;
}

const BACKUP_SWITCHES: BackupSwitch[] = [
	{
		key: "backup_store",
		label: "Also keep my settings with friends",
		summary:
			"Members of your private meshes keep an encrypted copy of the settings, which a restore fetches.",
		description:
			"A new backup replaces the old copy everywhere. Turning this off asks every holder to delete it.",
		icon: Upload,
	},
	{
		key: "backup_include_key",
		label: "Include the mesh key in the friends' copy",
		summary:
			"A copy a friend hands back then brings back the key and the meshes too.",
		description:
			"Anyone with that copy and its password can act as this instance.",
		icon: KeyRound,
	},
];

const HOLD_SWITCH: BackupSwitch = {
	key: "backup_hold",
	label: "Hold backups for members",
	summary: "Keeps members' encrypted backups here, one per member.",
	description:
		"Turning this off deletes them here, and their owners place them with other members.",
	icon: Server,
};

// Space for friends' backups, in KB. Presets outside the bounds the backend sends are left out.
const HOLD_PRESET_SIZES: { label: string; value: number }[] = [
	{ label: "Small", value: 2048 },
	{ label: "Medium", value: 8192 },
	{ label: "Large", value: 32768 },
];

const SOURCE_LABELS: Record<MeshRestoreSource, string> = {
	file: "A backup file",
	members: "The copy friends keep",
	own: "The copy kept here",
};

function saveFile(filename: string, text: string) {
	const blob = new Blob([text], { type: "application/json" });
	const url = URL.createObjectURL(blob);
	const link = document.createElement("a");
	link.href = url;
	link.download = filename;
	link.click();
	URL.revokeObjectURL(url);
}

function shortValue(value: unknown): string {
	const text =
		typeof value === "string" ? value : JSON.stringify(value ?? null);
	return text.length > 80 ? `${text.slice(0, 77)}...` : text;
}

function rowName(row: MeshRestoreRow): string {
	return row.key.map((part) => String(part)).join(", ");
}

function madeAt(seconds: number): string {
	return relativeTime(new Date(seconds * 1000).toISOString());
}

// Two cards, the one backup of the key, meshes and settings with its restore, and the backups held here for friends.
export default function MeshBackupCard({
	meshEnabled,
}: {
	meshEnabled: boolean;
}) {
	const queryClient = useQueryClient();
	const toast = useToast();
	const [password, setPassword] = useState("");
	const [repeat, setRepeat] = useState("");
	const [source, setSource] = useState<MeshRestoreSource>("file");
	const [fileText, setFileText] = useState<string | null>(null);
	const [chosenFile, setChosenFile] = useState<{
		name: string;
		size: number;
	} | null>(null);
	const [restorePassword, setRestorePassword] = useState("");
	// The backup file opened for this restore, kept with its password until the restore ends.
	const [opened, setOpened] = useState<MeshBackupImport | null>(null);
	const [preview, setPreview] = useState<MeshRestorePreview | null>(null);
	const [previewSource, setPreviewSource] =
		useState<MeshRestoreSource>("file");
	const [openTable, setOpenTable] = useState<string | null>(null);
	const [confirmRestore, setConfirmRestore] = useState(false);
	const [confirmDelete, setConfirmDelete] = useState(false);
	// The serial of the friends' copy whose preview already opened by itself, so it opens once.
	const autoPreviewed = useRef<number | null>(null);

	const { data: state } = useQuery({
		queryKey: BACKUP_QUERY_KEY,
		queryFn: async () => {
			const response = await api.get("/mesh/backup");
			return response.data as MeshBackupState;
		},
		refetchInterval: MESH_REFRESH_MS,
	});

	const refresh = () =>
		queryClient.invalidateQueries({ queryKey: MESH_QUERY_KEY });

	const saveMutation = useMutation({
		mutationFn: async (body: MeshBackupSettings) => {
			await api.put("/mesh/backup/settings", body);
		},
		onSuccess: () => {
			refresh();
		},
		onError: (error: any) => {
			toast.error("Couldn't change the backup settings", {
				description: errorDetail(error),
			});
		},
	});

	const createMutation = useMutation({
		mutationFn: async (value: string) => {
			const response = await api.post("/mesh/backup", {
				password: value,
			});
			return response.data as MeshBackupMade;
		},
		onSuccess: (result) => {
			saveFile(result.filename, result.backup);
			setPassword("");
			setRepeat("");
			refresh();
			toast.success("Backup saved", {
				description: `The file holds the mesh key, its meshes and ${result.rows} setting rows. Keep it apart from the password, which Kinora cannot recover.`,
			});
		},
		onError: (error: any) => {
			toast.error("Couldn't make the backup", {
				description: errorDetail(error),
			});
		},
	});

	const deleteMutation = useMutation({
		mutationFn: async () => {
			await api.delete("/mesh/backup");
		},
		onSuccess: () => {
			setConfirmDelete(false);
			refresh();
		},
		onError: (error: any) => {
			setConfirmDelete(false);
			toast.error("Couldn't delete the copy", {
				description: errorDetail(error),
			});
		},
	});

	const fetchMutation = useMutation({
		mutationFn: async () => {
			await api.post("/mesh/backup/fetch");
		},
		onSuccess: () => {
			refresh();
			toast.success("Asked friends for their copy", {
				description:
					"It shows here once a member that holds it is connected.",
			});
		},
		onError: (error: any) => {
			toast.error("Couldn't ask the members", {
				description: errorDetail(error),
			});
		},
	});

	const restoreBody = (from: MeshRestoreSource) => ({
		source: from,
		backup: from === "file" ? fileText : null,
		password: restorePassword,
	});

	const previewMutation = useMutation({
		mutationFn: async (from: MeshRestoreSource) => {
			const response = await api.post(
				"/mesh/backup/restore/preview",
				restoreBody(from),
			);
			return {
				from,
				result: response.data as MeshRestorePreview,
			};
		},
		onSuccess: ({ from, result }) => {
			setPreview(result);
			setPreviewSource(from);
			setOpenTable(null);
		},
		onError: (error: any) => {
			setPreview(null);
			toast.error("Couldn't open the backup", {
				description: errorDetail(error),
			});
		},
	});

	const importMutation = useMutation({
		mutationFn: async () => {
			const response = await api.post("/mesh/backup/import", {
				backup: fileText,
				password: restorePassword,
			});
			return response.data as MeshBackupImport;
		},
		onSuccess: (result) => {
			setOpened(result);
			setPreview(null);
			refresh();
			if (result.installed !== null) {
				toast.success("Mesh key installed", {
					description: `Rejoining ${result.installed} mesh(es) and asking friends for their copy of the settings.`,
				});
			} else {
				previewMutation.mutate("file");
			}
		},
		onError: (error: any) => {
			setOpened(null);
			toast.error("Couldn't open the backup", {
				description: errorDetail(error),
			});
		},
	});

	const restoreMutation = useMutation({
		mutationFn: async (digest: string) => {
			const response = await api.post("/mesh/backup/restore", {
				...restoreBody(previewSource),
				digest,
				confirm: true,
			});
			return response.data as MeshRestoreResult;
		},
		onSuccess: (result) => {
			setConfirmRestore(false);
			setPreview(null);
			setOpened(null);
			setRestorePassword("");
			refresh();
			toast.success("Settings restored", {
				description:
					`Added ${result.added} and changed ${result.changed} setting rows.` +
					(result.skipped.length
						? ` ${result.skipped.length} could not be written.`
						: ""),
			});
		},
		onError: (error: any) => {
			setConfirmRestore(false);
			toast.error("Couldn't restore the settings", {
				description: errorDetail(error),
			});
		},
	});

	// The copy friends sent back, when it is newer than the opened file.
	const fetched = state?.fetch;
	const newerFetched =
		!!opened &&
		!!fetched?.fetched_at &&
		fetched.serial !== null &&
		fetched.serial > opened.serial;

	// Once a friend sends a newer copy after the file installed the key, its preview opens by itself.
	const fetchedSerial = fetched?.serial ?? null;
	useEffect(() => {
		if (
			!newerFetched ||
			opened?.installed === null ||
			fetchedSerial === null ||
			autoPreviewed.current === fetchedSerial
		)
			return;
		autoPreviewed.current = fetchedSerial;
		previewMutation.mutate("members");
	}, [newerFetched, opened, fetchedSerial, previewMutation]);

	const downloadHeld = async (ownerKey: string) => {
		try {
			const response = await api.get(`/mesh/backup/held/${ownerKey}`);
			saveFile(response.data.filename, response.data.backup);
		} catch (error: any) {
			toast.error("Couldn't save the held backup", {
				description: errorDetail(error),
			});
		}
	};

	const readFile = async (file: File | undefined) => {
		if (!file) return;
		try {
			setFileText(await file.text());
			setChosenFile({ name: file.name, size: file.size });
			setOpened(null);
			setPreview(null);
		} catch {
			toast.error("Couldn't read the file");
		}
	};

	if (!state) return null;
	const settings = state.settings;
	const minPassword = state.limits.min_password;
	const capBytes = settings.backup_hold_cap_kb * 1024;

	const startCreate = () => {
		if (password.length < minPassword) {
			toast.error(`Use a password of at least ${minPassword} characters`);
			return;
		}
		if (password !== repeat) {
			toast.error("The two passwords differ");
			return;
		}
		createMutation.mutate(password);
	};

	const canOpen = restorePassword.length > 0 && !!fileText;
	const canPreview =
		restorePassword.length > 0 &&
		(source !== "members" || !!state.fetch?.fetched_at) &&
		(source !== "own" || !!state.own);
	const planTables = preview?.plan.tables ?? [];
	const pending = planTables.reduce(
		(total, table) => total + table.added.length + table.changed.length,
		0,
	);
	const holdPresets: SpacePreset[] = HOLD_PRESET_SIZES.filter(
		(preset) =>
			preset.value >= state.limits.hold_cap_kb_min &&
			preset.value <= state.limits.hold_cap_kb_max,
	).map((preset) => ({
		...preset,
		summary: `Room for about ${Math.floor((preset.value * 1024) / state.limits.max_blob)} backups.`,
	}));
	const switchRow = (entry: BackupSwitch) => {
		const on = settings[entry.key];
		return (
			<SwitchRow
				key={entry.key}
				checked={on}
				disabled={saveMutation.isPending}
				onToggle={() =>
					saveMutation.mutate({ ...settings, [entry.key]: !on })
				}
				icon={entry.icon}
				label={entry.label}
				summary={entry.summary}
				details={<p>{entry.description}</p>}
			/>
		);
	};
	const fetchStatus = state.fetch?.fetched_at
		? `Friends sent a copy ${relativeTime(state.fetch.fetched_at)} from ${state.fetch.holder ?? "a member"}, ${formatBytes(state.fetch.size)}.`
		: state.fetch?.requested_at
			? `Asked ${relativeTime(state.fetch.requested_at)}, waiting for a member that holds it to connect.`
			: "Nothing fetched yet.";
	const busy =
		importMutation.isPending ||
		previewMutation.isPending ||
		restoreMutation.isPending;

	return (
		<>
			<div className={cardClass}>
				<CardHeader
					icon={Archive}
					title="Backup"
					status={state.own ? "active" : "off"}
					statusTitle={state.own ? "Backup made" : "No backup yet"}
					intro="One file and one password bring back the mesh key, its meshes and the settings. Only the password opens it."
				/>

				<div className="grid grid-cols-1 md:grid-cols-2 gap-4">
					{BACKUP_SWITCHES.map(switchRow)}
				</div>

				<div className="p-3 bg-muted/50 rounded-lg space-y-2">
					<div className="flex items-center gap-2 text-sm font-medium">
						<Lock className="w-4 h-4 text-muted-foreground" />
						What a backup holds
					</div>
					<div className="text-xs text-muted-foreground">
						The mesh key with its meshes and member addresses,{" "}
						{state.included.join(", ")}.
					</div>
					<div className="text-xs text-muted-foreground">
						Never included, so a weak password cannot expose them,{" "}
						{state.left_out.join(", ").toLowerCase()}. Enter those
						again after a restore, which never clears one already
						set.
					</div>
				</div>

				<div className="grid grid-cols-1 md:grid-cols-2 gap-4">
					<div className="p-3 bg-muted/50 rounded-lg space-y-2">
						<div className="text-sm font-medium">Make a backup</div>
						<p className="text-xs text-muted-foreground">
							Kinora saves the file, encrypted with the password,
							and never stores the password, so a lost password
							cannot be recovered. Make a new backup after
							changing settings or rotating the key.
						</p>
						<input
							type="password"
							value={password}
							onChange={(e) => setPassword(e.target.value)}
							placeholder={`Password, at least ${minPassword} characters`}
							className={inputClass}
							autoComplete="new-password"
						/>
						<input
							type="password"
							value={repeat}
							onChange={(e) => setRepeat(e.target.value)}
							placeholder="Repeat the password"
							className={inputClass}
							autoComplete="new-password"
						/>
						<button
							type="button"
							onClick={startCreate}
							disabled={createMutation.isPending}
							className={actionButtonClass}
						>
							{createMutation.isPending ? (
								<Loader2 className="w-4 h-4 animate-spin" />
							) : (
								<Archive className="w-4 h-4" />
							)}
							Make backup
						</button>
					</div>

					<div className="p-3 bg-muted/50 rounded-lg space-y-2">
						<div className="text-sm font-medium">
							The copy friends keep
						</div>
						{!state.own ? (
							<p className="text-xs text-muted-foreground">
								No backup yet.
							</p>
						) : (
							<>
								<div className="text-xs text-muted-foreground">
									Made {relativeTime(state.own.created_at)},{" "}
									{formatBytes(state.own.size)} encrypted
									{state.own.includes_key
										? ", with the mesh key"
										: ""}
									.
								</div>
								{state.own.holders.length === 0 ? (
									<div className="text-xs text-muted-foreground">
										{settings.backup_store
											? "No member holds it yet. It goes out once a member that holds backups connects."
											: "Turn on Also keep my settings with friends to place it."}
									</div>
								) : (
									state.own.holders.map((holder) => (
										<div
											key={holder.public_key}
											className="text-xs"
										>
											<span className="font-medium">
												{holder.name}
											</span>
											<span className="text-muted-foreground">
												{" "}
												{holder.refused
													? `refused it, ${holder.refused}`
													: holder.current
														? `holds it, confirmed ${relativeTime(holder.confirmed_at)}`
														: "was sent it, waiting for its answer"}
											</span>
										</div>
									))
								)}
								<div className="flex flex-wrap items-center gap-2">
									<button
										type="button"
										onClick={() => setConfirmDelete(true)}
										disabled={deleteMutation.isPending}
										className={smallButtonClass}
									>
										<Trash2 className="w-3 h-3" />
										Delete copy
									</button>
								</div>
							</>
						)}
					</div>
				</div>

				<div className="p-3 bg-muted/50 rounded-lg space-y-2">
					<div className="flex items-center gap-2 text-sm font-medium">
						<RotateCcw className="w-4 h-4 text-muted-foreground" />
						Restore
					</div>
					<p className="text-xs text-muted-foreground">
						Open the backup file with its password. On a fresh
						install in no mesh, Kinora installs the mesh key,
						rejoins its meshes and asks friends for a newer copy of
						the settings. The preview lists every change, nothing
						applies until confirmed, and nothing is deleted.
					</p>
					<div className="flex flex-wrap items-center gap-2">
						<SelectDropdown<MeshRestoreSource>
							value={source}
							ariaLabel="Restore from"
							options={(
								Object.keys(
									SOURCE_LABELS,
								) as MeshRestoreSource[]
							).map((value) => ({
								value,
								label: SOURCE_LABELS[value],
							}))}
							onChange={(value) => {
								setSource(value);
								setPreview(null);
								setOpened(null);
							}}
							className="w-48 flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50"
						/>
						{source === "members" && (
							<button
								type="button"
								onClick={() => fetchMutation.mutate()}
								disabled={
									!meshEnabled || fetchMutation.isPending
								}
								className={smallButtonClass}
							>
								<Download className="w-3 h-3" />
								Ask friends
							</button>
						)}
					</div>
					{source === "members" && (
						<div className="text-xs text-muted-foreground">
							{fetchStatus}
						</div>
					)}
					{source === "file" && (
						<FilePicker
							accept="application/json,.json"
							file={chosenFile}
							placeholder="Choose a mesh backup .json file"
							onFile={readFile}
						/>
					)}
					<input
						type="password"
						value={restorePassword}
						onChange={(e) => {
							setRestorePassword(e.target.value);
							setPreview(null);
							setOpened(null);
						}}
						placeholder="Password of the backup"
						className={inputClass}
						autoComplete="off"
					/>
					{source === "file" ? (
						<button
							type="button"
							onClick={() => importMutation.mutate()}
							disabled={!canOpen || busy}
							className={actionButtonClass}
						>
							{importMutation.isPending ? (
								<Loader2 className="w-4 h-4 animate-spin" />
							) : (
								<FolderOpen className="w-4 h-4" />
							)}
							Open backup
						</button>
					) : (
						<button
							type="button"
							onClick={() => previewMutation.mutate(source)}
							disabled={!canPreview || busy}
							className={actionButtonClass}
						>
							{previewMutation.isPending ? (
								<Loader2 className="w-4 h-4 animate-spin" />
							) : (
								<Eye className="w-4 h-4" />
							)}
							Preview restore
						</button>
					)}

					{source === "file" && opened && (
						<div className="space-y-2">
							<div className="text-xs text-muted-foreground">
								Backup made {madeAt(opened.made)}, holding{" "}
								{opened.rows} setting rows.{" "}
								{opened.installed !== null
									? `Installed the mesh key and rejoining ${opened.installed} mesh(es).`
									: opened.identity?.reason
										? `${opened.identity.reason}.`
										: ""}
							</div>
							{opened.installed !== null && (
								<>
									<div className="text-xs text-muted-foreground">
										{newerFetched
											? `A friend sent a newer copy, made after this file. ${fetchStatus}`
											: `Waiting for a newer copy from friends. ${fetchStatus}`}
									</div>
									<div className="flex flex-wrap items-center gap-2">
										<button
											type="button"
											onClick={() =>
												previewMutation.mutate("file")
											}
											disabled={busy}
											className={smallButtonClass}
										>
											<Eye className="w-3 h-3" />
											Use the file&apos;s settings
										</button>
										{newerFetched && (
											<button
												type="button"
												onClick={() =>
													previewMutation.mutate(
														"members",
													)
												}
												disabled={busy}
												className={smallButtonClass}
											>
												<Eye className="w-3 h-3" />
												Use the newer copy
											</button>
										)}
										<button
											type="button"
											onClick={() =>
												fetchMutation.mutate()
											}
											disabled={
												!meshEnabled ||
												fetchMutation.isPending
											}
											className={smallButtonClass}
										>
											<Download className="w-3 h-3" />
											Ask friends again
										</button>
									</div>
								</>
							)}
						</div>
					)}

					{preview && (
						<div className="space-y-2">
							<div className="text-xs text-muted-foreground">
								{SOURCE_LABELS[previewSource]}, made{" "}
								{madeAt(preview.made)}.{" "}
								{pending === 0
									? "Every setting it holds matches this instance."
									: `${pending} setting rows would be added or changed.`}
							</div>
							{planTables.map((table) => (
								<div key={table.table} className="text-xs">
									<button
										type="button"
										onClick={() =>
											setOpenTable(
												openTable === table.table
													? null
													: table.table,
											)
										}
										className="text-left cursor-pointer"
									>
										<span className="font-medium">
											{table.label}
										</span>
										<span className="text-muted-foreground">
											{" "}
											{table.added.length} to add,{" "}
											{table.changed.length} to change,{" "}
											{table.same} unchanged
										</span>
									</button>
									{openTable === table.table && (
										<div className="mt-1 space-y-1">
											{table.added.map((row) => (
												<div
													key={`a-${rowName(row)}`}
													className="text-muted-foreground break-words"
												>
													Add {rowName(row)}
												</div>
											))}
											{table.changed.map((row) => (
												<div
													key={`c-${rowName(row)}`}
													className="text-muted-foreground break-words"
												>
													Change {rowName(row)},{" "}
													{Object.keys(row.values)
														.map(
															(column) =>
																`${column} from ${shortValue(row.before?.[column])} to ${shortValue(row.values[column])}`,
														)
														.join(", ")}
												</div>
											))}
										</div>
									)}
								</div>
							))}
							<button
								type="button"
								onClick={() => setConfirmRestore(true)}
								disabled={
									restoreMutation.isPending || pending === 0
								}
								className={actionButtonClass}
							>
								{restoreMutation.isPending ? (
									<Loader2 className="w-4 h-4 animate-spin" />
								) : (
									<RotateCcw className="w-4 h-4" />
								)}
								Restore these settings
							</button>
						</div>
					)}
				</div>

				<ConfirmModal
					isOpen={confirmRestore}
					title="Restore these settings"
					message={`Kinora adds and changes the ${pending} setting rows listed in the preview. Nothing is deleted, and settings the backup does not hold stay as they are.`}
					confirmText="Restore"
					variant="warning"
					onConfirm={() =>
						preview && restoreMutation.mutate(preview.digest)
					}
					onCancel={() => setConfirmRestore(false)}
				/>

				<ConfirmModal
					isOpen={confirmDelete}
					title="Delete the copy friends keep"
					message="The copy is deleted here, and every member holding it is asked to delete it too. Backup files and settings stay as they are."
					confirmText="Delete copy"
					variant="danger"
					onConfirm={() => deleteMutation.mutate()}
					onCancel={() => setConfirmDelete(false)}
				/>
			</div>

			<div className={cardClass}>
				<CardHeader
					icon={Server}
					title="Holding friends' backups"
					status={
						meshEnabled && settings.backup_hold ? "active" : "off"
					}
					intro="Keep encrypted backups for members of your meshes. Only each owner can read theirs."
				/>
				{switchRow(HOLD_SWITCH)}
				<div className="space-y-2">
					<div className="text-sm font-medium">Disk space</div>
					<p className="text-xs text-muted-foreground">
						Disk space Kinora may use for friends&apos; backups.{" "}
						{formatBytes(state.held_bytes)} of{" "}
						{formatBytes(capBytes)} in use, and each backup takes at
						most {formatBytes(state.limits.max_blob)}.
					</p>
					<SpacePresetPicker
						value={settings.backup_hold_cap_kb}
						unit="KB"
						presets={holdPresets}
						min={state.limits.hold_cap_kb_min}
						max={state.limits.hold_cap_kb_max}
						disabled={saveMutation.isPending}
						onSave={(value) =>
							saveMutation.mutate({
								...settings,
								backup_hold_cap_kb: value,
							})
						}
					/>
				</div>
				<div className="space-y-2">
					<div className="text-sm font-medium">Held here</div>
					{state.held.length === 0 ? (
						<p className="text-sm text-muted-foreground">
							{settings.backup_hold
								? "No member placed a backup here yet."
								: "This instance holds no backups for members."}
						</p>
					) : (
						state.held.map((entry) => (
							<div
								key={entry.owner_key}
								className="flex items-start gap-3 p-3 rounded-lg text-sm bg-muted/50"
							>
								<div className="flex-1 min-w-0">
									<div className="font-medium break-words">
										{entry.name}
										{entry.mesh_name && (
											<span className="text-xs text-muted-foreground font-normal">
												{" "}
												{entry.mesh_name}
											</span>
										)}
									</div>
									<div className="text-xs text-muted-foreground mt-0.5">
										{formatBytes(entry.size)} encrypted,
										stored {relativeTime(entry.stored_at)},
										kept until{" "}
										{relativeTime(entry.expires_at)} unless
										renewed.
									</div>
								</div>
								<button
									type="button"
									onClick={() =>
										downloadHeld(entry.owner_key)
									}
									className={smallButtonClass}
									title="Save the encrypted file to hand to that member, who opens it under Restore"
								>
									<Save className="w-3 h-3" />
									Save file
								</button>
							</div>
						))
					)}
				</div>
			</div>
		</>
	);
}
