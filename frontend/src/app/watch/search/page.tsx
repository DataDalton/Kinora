"use client";

import { Suspense } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import WatchSearch, {
	searchHref,
	searchTypeOf,
} from "@/components/watch/WatchSearch";

// Reads ?q=<query>&type=movie|show|anime|music, and keeps both in the address as they change.
function SearchRoute() {
	const router = useRouter();
	const searchParams = useSearchParams();
	const initialQuery = searchParams.get("q") ?? "";
	const initialType = searchTypeOf(searchParams.get("type"));
	return (
		<WatchSearch
			initialQuery={initialQuery}
			initialType={initialType}
			onQueryChange={(query, type) =>
				router.replace(searchHref(query, type), { scroll: false })
			}
		/>
	);
}

export default function WatchSearchPage() {
	return (
		<Suspense fallback={null}>
			<SearchRoute />
		</Suspense>
	);
}
