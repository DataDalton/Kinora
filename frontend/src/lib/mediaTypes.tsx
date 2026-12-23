import { useQuery } from "@tanstack/react-query";
import { Film, Mic2, Music, Music2, Sparkles, Tv } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { api } from "@/lib/api";

// One media type as GET /media-types serves it. The backend holds every label, scope and detail page.
export interface MediaTypeInfo {
	key: string;
	label: string;
	plural_label: string;
	scope: string;
	scope_label: string;
	// Detail page with an {id} placeholder.
	path: string;
	// Collection endpoint that adds and lists items of the type.
	api_path: string;
	download_as: string | null;
	// Download client category for types that download, such as movies or tv.
	category: string | null;
	has_folder: boolean;
}

export interface MediaScope {
	id: string;
	label: string;
	// Library page of the scope.
	path: string;
	// Media type a search of this library runs for, such as music for the music library.
	search_type: string;
}

export interface MediaTypeCatalog {
	media_types: MediaTypeInfo[];
	scopes: MediaScope[];
}

export const mediaTypesQuery = {
	queryKey: ["media-types"],
	queryFn: async () =>
		(await api.get("/media-types/")).data as MediaTypeCatalog,
	staleTime: Infinity,
};

// enabled is false where the page may have no session, so the request is not sent there.
export function useMediaTypes(enabled = true) {
	return useQuery({ ...mediaTypesQuery, enabled });
}

// Every download client category once, named by the library it belongs to, in display order.
export function downloadCategories(
	catalog: MediaTypeCatalog | undefined,
): { value: string; label: string }[] {
	const seen = new Set<string>();
	const categories: { value: string; label: string }[] = [];
	for (const type of catalog?.media_types ?? []) {
		if (!type.category || seen.has(type.category)) continue;
		seen.add(type.category);
		categories.push({ value: type.category, label: type.scope_label });
	}
	return categories;
}

// Lookups over the served catalog. Each returns null until the catalog has loaded.
export function mediaTypeOf(
	catalog: MediaTypeCatalog | undefined,
	key: string | null | undefined,
): MediaTypeInfo | null {
	return catalog?.media_types.find((type) => type.key === key) ?? null;
}

export function mediaItemPath(
	catalog: MediaTypeCatalog | undefined,
	key: string | null | undefined,
	id: number | null | undefined,
): string | null {
	const type = mediaTypeOf(catalog, key);
	return type && id != null ? type.path.replace("{id}", String(id)) : null;
}

export function scopeLabel(
	catalog: MediaTypeCatalog | undefined,
	scope: string,
): string {
	return catalog?.scopes.find((entry) => entry.id === scope)?.label ?? scope;
}

// Badge color for each library scope.
export const SCOPE_COLORS: Record<string, string> = {
	movies: "bg-blue-500",
	shows: "bg-purple-500",
	anime: "bg-pink-500",
	music: "bg-green-500",
};

// Icon for each library scope.
export const SCOPE_ICONS: Record<string, LucideIcon> = {
	movies: Film,
	shows: Tv,
	anime: Sparkles,
	music: Music2,
};

// Icon for each media type. Icons are drawn by the frontend, so they live here.
const MEDIA_TYPE_ICONS: Record<string, LucideIcon> = {
	movie: Film,
	show: Tv,
	anime: Sparkles,
	album: Music,
	artist: Mic2,
	track: Music2,
};

export function mediaTypeIcon(key: string | null | undefined): LucideIcon {
	return MEDIA_TYPE_ICONS[key ?? ""] ?? Film;
}
