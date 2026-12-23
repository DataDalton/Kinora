"use client";

import dynamic from "next/dynamic";
import { useState, type ReactNode } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	Compass,
	Library,
	Loader2,
	Lock,
	Pencil,
	Pin,
	PinOff,
	Plus,
	Trash2,
} from "lucide-react";
import ConfirmModal from "@/components/ConfirmModal";
import { usePermissions } from "@/contexts/PermissionContext";
import { apiErrorMessage } from "@/lib/apiError";
import {
	deleteCollection,
	getWatchCollectionItems,
	getWatchCollections,
	pinCollection,
	WATCH_QUERY_KEY,
	watchImageUrl,
	type WatchCollection,
	type WatchCollectionItems,
} from "@/lib/api/watch";

type WatchCollectionItemsList = WatchCollectionItems["items"];
import { seasonalDayLabel } from "./collectionRules";
import { useActiveProfile } from "./useViewerProfiles";
import WatchCard, { cardVariantFor } from "./WatchCard";
import { WatchEmptyState } from "./WatchPageParts";
import { hasPickableCards, PickSomethingLink, ShuffleButton } from "./WatchRow";

// The editor opens on request, so its code loads then.
const CollectionEditor = dynamic(() => import("./CollectionEditor"), {
	ssr: false,
});

// Libraries whose manage permission lets a user create a collection.
const MANAGED_LIBRARIES = ["movies", "shows", "anime", "music"];

// Whether the user may create collections. The server allows it with system.admin or the
// manage permission of any library, and kids profiles never edit.
export function useCanCreateCollections(): boolean {
	const { isAdmin, canManage } = usePermissions();
	const { data: profile } = useActiveProfile();
	if (profile?.isKids) return false;
	return isAdmin || MANAGED_LIBRARIES.some((library) => canManage(library));
}

// Whether the user may change this collection, as the server reported it.
function useCanEdit(collection: WatchCollection | null | undefined): boolean {
	const { data: profile } = useActiveProfile();
	return Boolean(
		collection?.canEdit && !collection.isSystem && !profile?.isKids,
	);
}

const actionButtonClass =
	"watch-focus inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-muted font-medium hover:bg-accent transition cursor-pointer disabled:opacity-50";

function SystemLabel() {
	return (
		<span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
			<Lock className="w-3 h-3" />
			Kept up to date by Kinora
		</span>
	);
}

function useDeleteCollection(onDeleted?: () => void) {
	const queryClient = useQueryClient();
	return useMutation({
		meta: { inlineError: true },
		mutationFn: (id: number) => deleteCollection(id),
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: [WATCH_QUERY_KEY] });
			onDeleted?.();
		},
	});
}

// Edit and delete buttons, the editor dialog and the delete confirmation of one collection.
function CollectionActions({
	collection,
	onDeleted,
}: {
	collection: WatchCollection;
	onDeleted?: () => void;
}) {
	const [editing, setEditing] = useState(false);
	const [confirming, setConfirming] = useState(false);
	const remove = useDeleteCollection(onDeleted);
	return (
		<>
			<button
				type="button"
				onClick={() => setEditing(true)}
				aria-label={`Edit ${collection.name}`}
				className={actionButtonClass}
			>
				<Pencil className="w-4 h-4" />
				Edit
			</button>
			<button
				type="button"
				onClick={() => setConfirming(true)}
				disabled={remove.isPending}
				aria-label={`Delete ${collection.name}`}
				className="watch-focus inline-flex items-center gap-2 px-4 py-2 rounded-lg text-destructive hover:bg-destructive/10 font-medium transition cursor-pointer disabled:opacity-50"
			>
				<Trash2 className="w-4 h-4" />
				Delete
			</button>
			{remove.isError && (
				<p className="text-sm text-destructive" role="alert">
					{apiErrorMessage(
						remove.error,
						"The collection could not be deleted.",
					)}
				</p>
			)}
			{editing && (
				<CollectionEditor
					collection={collection}
					onClose={() => setEditing(false)}
				/>
			)}
			<ConfirmModal
				isOpen={confirming}
				title="Delete collection"
				message={`Delete ${collection.name}? The items stay in the library.`}
				confirmText="Delete"
				variant="danger"
				onConfirm={() => {
					setConfirming(false);
					remove.mutate(collection.id);
				}}
				onCancel={() => setConfirming(false)}
			/>
		</>
	);
}

function NewCollectionButton() {
	const router = useRouter();
	const [open, setOpen] = useState(false);
	return (
		<>
			<button
				type="button"
				onClick={() => setOpen(true)}
				className="watch-focus inline-flex items-center gap-2 px-5 py-3 rounded-lg bg-primary text-primary-foreground font-semibold hover:opacity-90 transition cursor-pointer"
			>
				<Plus className="w-5 h-5" />
				New collection
			</button>
			{open && (
				<CollectionEditor
					collection={null}
					onClose={() => setOpen(false)}
					onSaved={(saved, created) => {
						if (created)
							router.push(`/watch/collections/${saved.id}`);
					}}
				/>
			)}
		</>
	);
}

function OutOfSeasonSwitch({
	checked,
	onChange,
}: {
	checked: boolean;
	onChange: (value: boolean) => void;
}) {
	return (
		<label className="inline-flex items-center gap-3 cursor-pointer">
			<button
				type="button"
				role="switch"
				aria-checked={checked}
				aria-label="Show seasonal collections out of season"
				onClick={() => onChange(!checked)}
				className={`watch-focus relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors cursor-pointer ${
					checked ? "bg-primary" : "bg-muted"
				}`}
			>
				<span
					className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
						checked ? "translate-x-6" : "translate-x-1"
					}`}
				/>
			</button>
			<span className="text-sm">
				Show seasonal collections out of season
			</span>
		</label>
	);
}

function CollectionListActions({
	collection,
}: {
	collection: WatchCollection;
}) {
	const canEdit = useCanEdit(collection);
	if (collection.isSystem)
		return (
			<div className="px-4 pb-4">
				<SystemLabel />
			</div>
		);
	if (!canEdit) return null;
	return (
		<div className="flex flex-wrap items-center gap-2 px-4 pb-4">
			<CollectionActions collection={collection} />
		</div>
	);
}

const COLLECTION_KIND_LABELS: Record<string, string> = {
	manual: "Collection",
	smart: "Smart collection",
	franchise: "Franchise",
	seasonal: "Seasonal",
};

function usePinCollection() {
	const queryClient = useQueryClient();
	return useMutation({
		mutationFn: ({ id, pinned }: { id: number; pinned: boolean }) =>
			pinCollection(id, pinned),
		onSuccess: () =>
			queryClient.invalidateQueries({ queryKey: [WATCH_QUERY_KEY] }),
	});
}

function PinButton({ collection }: { collection: WatchCollection }) {
	const pin = usePinCollection();
	return (
		<button
			type="button"
			onClick={() =>
				pin.mutate({ id: collection.id, pinned: !collection.pinned })
			}
			disabled={pin.isPending}
			aria-pressed={collection.pinned}
			className="watch-focus inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-muted font-medium hover:bg-accent transition cursor-pointer disabled:opacity-50"
		>
			{collection.pinned ? (
				<PinOff className="w-4 h-4" />
			) : (
				<Pin className="w-4 h-4" />
			)}
			{collection.pinned ? "Unpin from Home" : "Pin to Home"}
		</button>
	);
}

function centered(content: ReactNode) {
	return (
		<div
			className="flex flex-col items-center justify-center gap-4 text-center px-4"
			style={{ minHeight: "100vh" }}
		>
			{content}
		</div>
	);
}

export function WatchCollectionList() {
	const [outOfSeason, setOutOfSeason] = useState(false);
	const canCreate = useCanCreateCollections();
	const { data, isPending, isError } = useQuery({
		queryKey: [
			WATCH_QUERY_KEY,
			"collections",
			...(outOfSeason ? ["all"] : []),
		],
		queryFn: () => getWatchCollections(outOfSeason),
		staleTime: 60_000,
	});

	if (isPending)
		return centered(
			<Loader2 className="w-12 h-12 animate-spin text-muted-foreground" />,
		);
	if (isError)
		return centered(
			<p className="text-lg text-muted-foreground">
				Collections could not be loaded.
			</p>,
		);

	return (
		<div style={{ padding: "96px var(--watch-gutter) 48px" }}>
			<div className="flex flex-wrap items-center gap-4 mb-8">
				<h1
					className="font-bold"
					style={{ fontSize: "clamp(1.75rem, 3vw, 2.75rem)" }}
				>
					Collections
				</h1>
				<div className="flex flex-wrap items-center gap-4 ml-auto">
					<OutOfSeasonSwitch
						checked={outOfSeason}
						onChange={setOutOfSeason}
					/>
					{canCreate && <NewCollectionButton />}
				</div>
			</div>
			{data.length === 0 ? (
				<WatchEmptyState
					icon={Library}
					title="No collections yet"
					text="There are no collections yet."
					actions={[
						{ href: "/watch", label: "Browse", icon: Compass },
					]}
				>
					{canCreate && <NewCollectionButton />}
				</WatchEmptyState>
			) : (
				<ul
					className="grid gap-5"
					style={{
						gridTemplateColumns:
							"repeat(auto-fill, minmax(min(100%, 300px), 1fr))",
					}}
				>
					{data.map((collection) => {
						const image = watchImageUrl(
							collection.backdropPath ?? collection.posterPath,
							"w780",
						);
						return (
							<li
								key={collection.id}
								className="watch-card-group rounded-xl overflow-hidden bg-card border border-border"
							>
								<Link
									href={`/watch/collections/${collection.id}`}
									className="watch-card-link block"
								>
									<div
										className="relative bg-muted"
										style={{ aspectRatio: "16 / 9" }}
									>
										{image ? (
											// eslint-disable-next-line @next/next/no-img-element -- collection artwork
											<img
												src={image}
												alt=""
												loading="lazy"
												className="absolute inset-0 w-full h-full object-cover"
											/>
										) : (
											<div className="absolute inset-0 flex items-center justify-center text-muted-foreground">
												<Library className="w-10 h-10" />
											</div>
										)}
										{collection.pinned && (
											<span className="absolute top-2 right-2 p-1.5 rounded-full bg-black/70 text-white">
												<Pin className="w-4 h-4" />
											</span>
										)}
									</div>
									<div className="p-4">
										<p className="text-lg font-semibold truncate">
											{collection.name}
										</p>
										<p className="text-sm text-muted-foreground">
											{COLLECTION_KIND_LABELS[
												collection.kind
											] ?? "Collection"}
											{" · "}
											{collection.itemCount === 1
												? "1 item"
												: `${collection.itemCount} items`}
										</p>
										{collection.kind === "seasonal" &&
											collection.seasonalStart &&
											collection.seasonalEnd && (
												<p className="text-sm text-muted-foreground">
													{seasonalDayLabel(
														collection.seasonalStart,
													)}
													{" to "}
													{seasonalDayLabel(
														collection.seasonalEnd,
													)}
												</p>
											)}
									</div>
								</Link>
								<CollectionListActions
									collection={collection}
								/>
							</li>
						);
					})}
				</ul>
			)}
		</div>
	);
}

export function WatchCollectionView({ id }: { id: number }) {
	const { data, isPending, isError } = useQuery({
		queryKey: [WATCH_QUERY_KEY, "collection", id],
		queryFn: () => getWatchCollectionItems(id),
		staleTime: 30_000,
	});
	// The list carries the pin state when the item endpoint leaves the collection out.
	const { data: collections } = useQuery({
		queryKey: [WATCH_QUERY_KEY, "collections"],
		queryFn: () => getWatchCollections(),
		staleTime: 60_000,
	});
	const router = useRouter();

	if (isPending)
		return centered(
			<Loader2 className="w-12 h-12 animate-spin text-muted-foreground" />,
		);
	if (isError)
		return centered(
			<p className="text-lg text-muted-foreground">
				This collection is not available.
			</p>,
		);

	const listed = collections?.find((entry) => entry.id === id);
	const collection = listed
		? { ...listed, ...(data.collection ?? {}), pinned: listed.pinned }
		: data.collection;
	return (
		<CollectionViewBody
			id={id}
			collection={collection}
			items={data.items}
			onDeleted={() => router.push("/watch/collections")}
		/>
	);
}

function CollectionViewBody({
	id,
	collection,
	items,
	onDeleted,
}: {
	id: number;
	collection: WatchCollection | null;
	items: WatchCollectionItemsList;
	onDeleted: () => void;
}) {
	const canEdit = useCanEdit(collection);

	return (
		<div style={{ padding: "96px var(--watch-gutter) 48px" }}>
			<div className="flex flex-wrap items-center gap-4 mb-2">
				<h1
					className="font-bold"
					style={{ fontSize: "clamp(1.75rem, 3vw, 2.75rem)" }}
				>
					{collection?.name ?? "Collection"}
				</h1>
				{collection?.isSystem && <SystemLabel />}
			</div>
			{collection?.description && (
				<p
					className="text-lg text-muted-foreground mb-4"
					style={{ maxWidth: 760 }}
				>
					{collection.description}
				</p>
			)}
			<div className="flex flex-wrap gap-3 mb-8">
				<ShuffleButton
					scope="collection"
					value={String(id)}
					label={`Shuffle ${collection?.name ?? "collection"}`}
				/>
				{hasPickableCards(items) && (
					<PickSomethingLink
						scope="collection"
						value={String(id)}
						label={`Pick something from ${collection?.name ?? "this collection"}`}
					/>
				)}
				{collection && <PinButton collection={collection} />}
				{collection && canEdit && (
					<CollectionActions
						collection={collection}
						onDeleted={onDeleted}
					/>
				)}
			</div>
			{items.length === 0 ? (
				<WatchEmptyState
					compact
					icon={Library}
					title="Empty collection"
					text="Nothing in this collection can be shown."
				/>
			) : (
				<div className="flex flex-wrap gap-4">
					{items.map((card) => (
						<WatchCard
							key={`${card.mediaType}:${card.id}`}
							card={card}
							variant={cardVariantFor(card)}
							siblings={items}
						/>
					))}
				</div>
			)}
		</div>
	);
}
