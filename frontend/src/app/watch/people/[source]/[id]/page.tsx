"use client";

import { Suspense } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import PersonView from "@/components/watch/PersonView";

function PersonRoute() {
	const params = useParams();
	const source = String(params.source);
	const id = Number(params.id);

	if ((source !== "tmdb" && source !== "anilist") || !Number.isInteger(id)) {
		return (
			<div
				className="flex flex-col items-center justify-center gap-4 text-center px-4"
				style={{ minHeight: "100vh" }}
			>
				<p className="text-lg text-muted-foreground">
					This address does not point to a person.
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
	return <PersonView key={`${source}-${id}`} source={source} id={id} />;
}

export default function WatchPersonPage() {
	return (
		<Suspense fallback={null}>
			<PersonRoute />
		</Suspense>
	);
}
