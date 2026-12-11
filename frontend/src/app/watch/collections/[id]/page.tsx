"use client";

import { Suspense } from "react";
import { useParams } from "next/navigation";
import { WatchCollectionView } from "@/components/watch/WatchCollections";

function CollectionRoute() {
	const params = useParams();
	const id = Number(params.id);
	if (!Number.isInteger(id)) {
		return (
			<p
				className="text-lg text-muted-foreground text-center"
				style={{ padding: "120px 16px" }}
			>
				This address does not point to a collection.
			</p>
		);
	}
	return <WatchCollectionView key={id} id={id} />;
}

export default function WatchCollectionPage() {
	return (
		<Suspense fallback={null}>
			<CollectionRoute />
		</Suspense>
	);
}
