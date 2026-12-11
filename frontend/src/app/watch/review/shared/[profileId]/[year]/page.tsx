"use client";

import { Suspense } from "react";
import { useParams } from "next/navigation";
import { SharedYearReview } from "@/components/watch/YearReview";

function SharedReviewRoute() {
	const params = useParams();
	const profileId = Number(params.profileId);
	const year = Number(params.year);
	if (!Number.isInteger(profileId) || !Number.isInteger(year)) {
		return (
			<p
				className="text-lg text-muted-foreground"
				style={{ padding: "96px var(--watch-gutter) 48px" }}
			>
				This address does not point to a year in review.
			</p>
		);
	}
	return <SharedYearReview profileId={profileId} year={year} />;
}

export default function SharedReviewPage() {
	return (
		<Suspense fallback={null}>
			<SharedReviewRoute />
		</Suspense>
	);
}
