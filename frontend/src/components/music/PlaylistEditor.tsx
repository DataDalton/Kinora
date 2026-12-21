"use client";

import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { ListMusic, Loader2, Sparkles, X } from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import { usePermissions } from "@/contexts/PermissionContext";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { useActiveProfile } from "@/components/watch/useViewerProfiles";
import { api } from "@/lib/api";
import { apiErrorMessage } from "@/lib/apiError";
import {
	createPlaylist,
	previewSmartPlaylist,
	updatePlaylist,
	type PlaylistDetail,
	type PlaylistInput,
	type PlaylistKind,
	type PlaylistSummary,
	type PlaylistVisibility,
	type SmartSort,
	type TrackCard,
} from "@/lib/api/musicLibrary";
import SmartRuleBuilder from "./SmartRuleBuilder";
import {
	buildSmartRules,
	draftFromSmartCondition,
	MAX_TRACK_LIMIT,
	newSmartCondition,
	SORT_OPTIONS,
	type SmartDraft,
} from "./smartRules";
import { withCleanup } from "@/lib/withCleanup";

const FIELD_CLASS =
	"w-full px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm";
const DROPDOWN_CLASS =
	"w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50";

export const VISIBILITY_OPTIONS: SelectOption<PlaylistVisibility>[] = [
	{
		value: "private",
		label: "Only me",
		description: "Nobody else sees this playlist.",
	},
	{
		value: "shared",
		label: "Others can listen",
		description: "People it is shared with can play it.",
	},
	{
		value: "collaborative",
		label: "Others can listen and edit",
		description:
			"People it is shared with can add, remove and reorder songs.",
	},
];

const KIND_OPTIONS: SelectOption<PlaylistKind>[] = [
	{
		value: "manual",
		label: "Songs I pick",
		description: "Add songs from any track, album, artist or playlist.",
	},
	{
		value: "smart",
		label: "Smart playlist",
		description: "Fills itself from rules and keeps up to date.",
	},
];

// How long typing pauses before the smart preview reloads.
const PREVIEW_DELAY_MS = 400;
const PREVIEW_ROWS = 8;

interface ShareUser {
	id: number;
	username: string;
	displayName: string;
}

// People the playlist can be shared with by name, from the user directory every signed-in
// account may read. The owner is left out, since a playlist is always theirs.
function useShareUsers(enabled: boolean): ShareUser[] | null {
	const { user } = usePermissions();
	const ownId = user?.id ?? null;
	const { data } = useQuery({
		queryKey: ["users", "directory"],
		queryFn: async () =>
			((await api.get("/users/directory")).data?.users ??
				[]) as ShareUser[],
		enabled,
		staleTime: 5 * 60 * 1000,
	});
	if (!enabled || !Array.isArray(data)) return null;
	return data.filter((person) => person.id !== ownId);
}

function Field({ label, children }: { label: string; children: ReactNode }) {
	return (
		<label className="block space-y-1">
			<span className="text-sm font-medium">{label}</span>
			{children}
		</label>
	);
}

// Shows the songs smart rules match right now, reloading after each change.
function SmartPreview({
	match,
	conditions,
	sort,
	limit,
}: {
	match: "all" | "any";
	conditions: SmartDraft[];
	sort: SmartSort;
	limit: number | null;
}) {
	const built = buildSmartRules(match, conditions);
	const rulesKey = "rules" in built ? JSON.stringify(built.rules) : null;
	const [settled, setSettled] = useState<string | null>(rulesKey);
	useEffect(() => {
		const timer = window.setTimeout(
			() => setSettled(rulesKey),
			PREVIEW_DELAY_MS,
		);
		return () => window.clearTimeout(timer);
	}, [rulesKey]);

	const { data, isFetching, error } = useQuery({
		queryKey: ["music-library", "smart-preview", settled, sort, limit],
		queryFn: () =>
			previewSmartPlaylist(JSON.parse(settled as string), sort, limit),
		enabled: settled !== null,
	});

	if ("error" in built)
		return (
			<p className="text-sm text-muted-foreground" role="status">
				{built.error}
			</p>
		);
	const tracks: TrackCard[] = data?.tracks ?? [];
	return (
		<section aria-label="Preview" className="space-y-2">
			<p
				className="flex items-center gap-2 text-sm font-medium"
				role="status"
			>
				{isFetching && <Loader2 className="w-4 h-4 animate-spin" />}
				{error
					? apiErrorMessage(error, "The preview could not load.")
					: data
						? data.total === 1
							? "1 song matches right now"
							: `${data.total} songs match right now`
						: "Loading the preview"}
			</p>
			{tracks.length > 0 && (
				<ol className="space-y-1 text-sm">
					{tracks.slice(0, PREVIEW_ROWS).map((track) => (
						<li key={track.id} className="flex gap-2 min-w-0">
							<span className="truncate font-medium">
								{track.title}
							</span>
							<span className="truncate text-muted-foreground">
								{track.artistName}
							</span>
						</li>
					))}
				</ol>
			)}
		</section>
	);
}

// Makes a playlist or changes one: its name, description, who may see and edit it, and
// for a smart playlist its rules, order and length, with a live preview of the songs.
export default function PlaylistEditor({
	playlist,
	initialKind = "manual",
	onDone,
	onClose,
}: {
	playlist: PlaylistSummary | null;
	initialKind?: PlaylistKind;
	onDone: (saved: PlaylistDetail) => void;
	onClose: () => void;
}) {
	const { data: profile } = useActiveProfile();
	const isKids = profile?.isKids ?? false;
	const [name, setName] = useState(playlist?.name ?? "");
	const [description, setDescription] = useState(playlist?.description ?? "");
	const [kind, setKind] = useState<PlaylistKind>(
		playlist?.kind ?? initialKind,
	);
	const [visibility, setVisibility] = useState<PlaylistVisibility>(
		playlist?.visibility ?? "private",
	);
	// Empty shares with everyone.
	const [sharedWith, setSharedWith] = useState<number[]>(
		playlist?.sharedWith ?? [],
	);
	const [match, setMatch] = useState<"all" | "any">(
		playlist?.rules?.match ?? "all",
	);
	const [conditions, setConditions] = useState<SmartDraft[]>(() =>
		playlist?.rules?.conditions?.length
			? playlist.rules.conditions.map(draftFromSmartCondition)
			: [newSmartCondition()],
	);
	const [sort, setSort] = useState<SmartSort>(playlist?.sort ?? "random");
	const [limitText, setLimitText] = useState(
		playlist?.limit ? String(playlist.limit) : "",
	);
	const [saving, setSaving] = useState(false);
	const [error, setError] = useState<string | null>(null);
	const backdrop = useModalDismiss({ onClose, disabled: saving });
	const users = useShareUsers(visibility !== "private");
	const limit = limitText ? Number(limitText) : null;

	const save = async (event: FormEvent) => {
		event.preventDefault();
		if (!name.trim()) {
			setError("Give the playlist a name.");
			return;
		}
		const input: PlaylistInput = {
			name: name.trim(),
			description: description.trim() || null,
			kind,
			visibility,
			sharedWith: visibility === "private" ? [] : sharedWith,
		};
		if (kind === "smart") {
			const built = buildSmartRules(match, conditions);
			if ("error" in built) {
				setError(built.error);
				return;
			}
			if (limit !== null && (limit < 1 || limit > MAX_TRACK_LIMIT)) {
				setError(
					`The song limit is a whole number from 1 to ${MAX_TRACK_LIMIT}.`,
				);
				return;
			}
			input.rules = built.rules;
			input.sort = sort;
			input.limit = limit;
		}
		setSaving(true);
		setError(null);
		await withCleanup(
			async () => {
				try {
					const saved = playlist
						? await updatePlaylist(playlist.id, {
								name: input.name,
								description: input.description,
								visibility: input.visibility,
								sharedWith: input.sharedWith,
								...(kind === "smart"
									? {
											rules: input.rules,
											sort: input.sort,
											limit: input.limit,
										}
									: {}),
							})
						: await createPlaylist(input);
					onDone(saved);
				} catch (cause) {
					setError(
						apiErrorMessage(
							cause,
							"The playlist could not be saved.",
						),
					);
				}
			},
			() => {
				setSaving(false);
			},
		);
	};

	const userOptions: SelectOption<number>[] = (users ?? [])
		.filter((user) => !sharedWith.includes(user.id))
		.map((user) => ({
			value: user.id,
			label: user.displayName || user.username,
		}));
	const nameOf = (id: number) => {
		const person = users?.find((user) => user.id === id);
		return person ? person.displayName || person.username : `User ${id}`;
	};

	return (
		<div
			className="fixed inset-0 backdrop-blur-sm bg-background/50 z-[60] flex items-center justify-center p-4"
			{...backdrop}
		>
			<form
				role="dialog"
				aria-modal="true"
				aria-label={playlist ? "Edit playlist" : "New playlist"}
				onSubmit={save}
				className="bg-background rounded-lg w-full border border-border shadow-2xl flex flex-col"
				style={{
					maxWidth: kind === "smart" ? 960 : 560,
					maxHeight: "90vh",
				}}
			>
				<div className="flex items-center gap-3 p-6 pb-4">
					{kind === "smart" ? (
						<Sparkles className="w-6 h-6 text-primary" />
					) : (
						<ListMusic className="w-6 h-6 text-primary" />
					)}
					<h2 className="text-xl font-bold flex-1">
						{playlist ? "Edit playlist" : "New playlist"}
					</h2>
					<button
						type="button"
						onClick={onClose}
						aria-label="Close"
						className="p-2 rounded-full hover:bg-muted transition cursor-pointer"
					>
						<X className="w-4 h-4" />
					</button>
				</div>
				<div className="px-6 space-y-4 overflow-y-auto flex-1">
					<Field label="Name">
						<input
							value={name}
							onChange={(event) => setName(event.target.value)}
							maxLength={200}
							autoFocus
							className={FIELD_CLASS}
						/>
					</Field>
					<Field label="Description">
						<textarea
							value={description}
							onChange={(event) =>
								setDescription(event.target.value)
							}
							maxLength={2000}
							rows={2}
							className={FIELD_CLASS}
						/>
					</Field>
					{!playlist && (
						<div className="space-y-1">
							<span className="text-sm font-medium">Type</span>
							<SelectDropdown
								value={kind}
								options={KIND_OPTIONS}
								onChange={setKind}
								ariaLabel="Playlist type"
								className={DROPDOWN_CLASS}
							/>
						</div>
					)}
					<div className="space-y-1">
						<span className="text-sm font-medium">
							Who can use it
						</span>
						<SelectDropdown
							value={visibility}
							options={VISIBILITY_OPTIONS}
							onChange={setVisibility}
							ariaLabel="Who can use it"
							className={DROPDOWN_CLASS}
						/>
					</div>
					{visibility !== "private" && (
						<div className="space-y-2">
							<span className="text-sm font-medium">
								Shared with
							</span>
							<div className="flex flex-wrap gap-2 items-center">
								{sharedWith.length === 0 ? (
									<span className="px-3 py-1.5 rounded-lg bg-muted text-sm">
										Everyone on this server
									</span>
								) : (
									sharedWith.map((id) => (
										<button
											key={id}
											type="button"
											onClick={() =>
												setSharedWith(
													sharedWith.filter(
														(entry) => entry !== id,
													),
												)
											}
											aria-label={`Stop sharing with ${nameOf(id)}`}
											className="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg bg-muted text-sm font-medium hover:bg-accent transition cursor-pointer"
										>
											{nameOf(id)}
											<X className="w-4 h-4" />
										</button>
									))
								)}
								{userOptions.length > 0 && (
									<div style={{ width: 220 }}>
										<SelectDropdown
											value={0}
											options={userOptions}
											onChange={(id) =>
												setSharedWith([
													...sharedWith,
													id,
												])
											}
											placeholder="Share with a person"
											ariaLabel="Share with a person"
											className={DROPDOWN_CLASS}
										/>
									</div>
								)}
							</div>
						</div>
					)}
					{kind === "smart" && (
						<>
							<SmartRuleBuilder
								match={match}
								conditions={conditions}
								isKids={isKids}
								onMatchChange={setMatch}
								onChange={setConditions}
							/>
							<div className="flex flex-wrap gap-4">
								<div
									className="space-y-1"
									style={{ width: 240 }}
								>
									<span className="text-sm font-medium">
										Order
									</span>
									<SelectDropdown
										value={sort}
										options={SORT_OPTIONS}
										onChange={setSort}
										ariaLabel="Order"
										className={DROPDOWN_CLASS}
									/>
								</div>
								<label
									className="block space-y-1"
									style={{ width: 200 }}
								>
									<span className="text-sm font-medium">
										Most songs
									</span>
									<input
										value={limitText}
										inputMode="numeric"
										onChange={(event) =>
											setLimitText(
												event.target.value.replace(
													/[^\d]/g,
													"",
												),
											)
										}
										placeholder="No limit"
										className={FIELD_CLASS}
									/>
								</label>
							</div>
							<div className="p-4 rounded-xl border border-border bg-card">
								<SmartPreview
									match={match}
									conditions={conditions}
									sort={sort}
									limit={limit}
								/>
							</div>
						</>
					)}
				</div>
				<div className="p-6 pt-4 space-y-3">
					{error && (
						<p role="alert" className="text-sm text-destructive">
							{error}
						</p>
					)}
					<div className="flex gap-3 justify-end">
						<button
							type="button"
							onClick={onClose}
							className="px-6 py-2 bg-muted text-foreground rounded-lg hover:opacity-90 cursor-pointer transition"
						>
							Cancel
						</button>
						<button
							type="submit"
							disabled={saving}
							className="flex items-center gap-2 px-6 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 cursor-pointer transition disabled:opacity-50"
						>
							{saving && (
								<Loader2 className="w-4 h-4 animate-spin" />
							)}
							{playlist ? "Save" : "Create"}
						</button>
					</div>
				</div>
			</form>
		</div>
	);
}
