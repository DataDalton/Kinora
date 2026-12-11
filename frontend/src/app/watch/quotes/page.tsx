"use client";

import { Suspense } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import QuoteSearch from "@/components/watch/QuoteSearch";

function QuotesRoute() {
	const router = useRouter();
	const searchParams = useSearchParams();
	return (
		<QuoteSearch
			initialQuery={searchParams.get("q") ?? ""}
			onQueryChange={(query) =>
				router.replace(
					query
						? `/watch/quotes?q=${encodeURIComponent(query)}`
						: "/watch/quotes",
					{ scroll: false },
				)
			}
		/>
	);
}

export default function WatchQuotesPage() {
	return (
		<Suspense fallback={null}>
			<QuotesRoute />
		</Suspense>
	);
}
