"use client";

import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { IndexerMediaType, useProfileOptions } from "./profileOptions";

interface IndexerName {
	name: string;
}

// Indexers a profile can pick for one media type. The built-in defaults come first, in
// priority order, followed by user-defined indexers enabled for search that cover the type.
export function useIndexerOptions(mediaType: IndexerMediaType): string[] {
	const { options } = useProfileOptions();
	const { data } = useQuery<IndexerName[]>({
		queryKey: ["indexer-names", mediaType],
		queryFn: async () =>
			(
				await api.get("/indexers/names", {
					params: { media_type: mediaType },
				})
			).data,
		staleTime: 60_000,
	});
	const builtIn = options.default_indexers[mediaType];
	const custom = (data ?? [])
		.map((indexer) => indexer.name)
		.filter((name) => !builtIn.includes(name));
	return [...builtIn, ...custom];
}
