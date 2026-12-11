"use client";

import { Suspense } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Loader2 } from "lucide-react";
import WatchDetailView from "@/components/watch/WatchDetailView";
import { isDetailMediaType } from "@/lib/api/watch";

function DetailRoute() {
	const params = useParams();
	const mediaType = String(params.mediaType);
	const id = Number(params.id);

	if (!isDetailMediaType(mediaType) || !Number.isInteger(id)) {
		return (
			<div
				className="flex flex-col items-center justify-center gap-4 text-center px-4"
				style={{ minHeight: "100vh" }}
			>
				<p className="text-lg text-muted-foreground">
					This address does not point to a title.
				</p>
				<Link
					href="/watch"
					className="watch-focus px-5 py-3 rounded-lg bg-primary text-primary-foreground font-semibold hover:opacity-90 transition"
				>
					Go to Home
				</Link>
			</div>
		);
	}
	return (
		<WatchDetailView
			key={`${mediaType}-${id}`}
			mediaType={mediaType}
			id={id}
		/>
	);
}

export default function WatchDetailPage() {
	return (
		<Suspense
			fallback={
				<div
					className="flex items-center justify-center"
					style={{ minHeight: "100vh" }}
				>
					<Loader2 className="w-12 h-12 animate-spin text-muted-foreground" />
				</div>
			}
		>
			<DetailRoute />
		</Suspense>
	);
}
