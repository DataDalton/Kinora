"use client";

import { Suspense } from "react";
import WatchMusic from "@/components/watch/WatchMusic";

export default function WatchMusicPage() {
	return (
		<Suspense fallback={null}>
			<WatchMusic />
		</Suspense>
	);
}
