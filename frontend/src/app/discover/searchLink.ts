// Links into the search on the Discover page. The query lives in the q parameter and the
// media type in type, so a search can be linked, reloaded and stepped through with Back.

export function discoverSearchHref(query: string, type?: string): string {
	const params = new URLSearchParams();
	if (type && type !== "all") params.set("type", type);
	if (query) params.set("q", query);
	const search = params.toString();
	return search ? `/discover?${search}` : "/discover";
}

// Where an old /search link goes. Both its q and query parameters carry the search, and
// its type parameter is kept.
export function searchRedirectHref(params: URLSearchParams): string {
	return discoverSearchHref(
		params.get("q") || params.get("query") || "",
		params.get("type") || undefined,
	);
}

// The Discover URL with the search changed and every other parameter kept, such as the tab.
export function withSearch(
	params: URLSearchParams,
	query: string,
	type: string,
): string {
	const next = new URLSearchParams(params);
	next.delete("query");
	if (query) next.set("q", query);
	else next.delete("q");
	if (type && type !== "all") next.set("type", type);
	else next.delete("type");
	const search = next.toString();
	return search ? `/discover?${search}` : "/discover";
}
