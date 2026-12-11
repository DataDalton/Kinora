"use client";

import { Suspense, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Loader2 } from "lucide-react";
import { searchRedirectHref } from "@/app/discover/searchLink";

// Search moved into the Discover page. Old links, such as /search?q=... or
// /search?type=music&query=..., open the same search there.
function SearchRedirect() {
	const router = useRouter();
	const searchParams = useSearchParams();
	const target = searchRedirectHref(
		new URLSearchParams(searchParams.toString()),
	);
	useEffect(() => {
		router.replace(target);
	}, [router, target]);
	return (
		<div className="min-h-screen flex items-center justify-center gap-2 text-muted-foreground">
			<Loader2 className="w-5 h-5 animate-spin" />
			Opening Discover
		</div>
	);
}

export default function SearchPage() {
	return (
		<Suspense fallback={<div className="min-h-screen" />}>
			<SearchRedirect />
		</Suspense>
	);
}
