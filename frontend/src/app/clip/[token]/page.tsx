"use client";

import { useParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { AlertCircle, Loader2, Scissors } from "lucide-react";
import { apiErrorMessage } from "@/lib/apiError";
import { getPublicClip, type PublicClip } from "@/lib/api/playerExtras";

// The page an expiring clip link opens, without an account. It shows the clip and nothing else.
export default function PublicClipPage() {
	return (
		<Suspense
			fallback={
				<div className="w-full h-full flex items-center justify-center">
					<Loader2 className="w-12 h-12 text-white animate-spin" />
				</div>
			}
		>
			<PublicClip />
		</Suspense>
	);
}

function PublicClip() {
	const params = useParams();
	const token = String(params.token ?? "");
	const [clip, setClip] = useState<PublicClip | null>(null);
	const [error, setError] = useState<string | null>(null);

	useEffect(() => {
		let active = true;
		getPublicClip(token).then(
			(found) => {
				if (active) setClip(found);
			},
			(failure) => {
				if (active)
					setError(
						apiErrorMessage(
							failure,
							"This clip link has ended or never existed.",
						),
					);
			},
		);
		return () => {
			active = false;
		};
	}, [token]);

	const heading = clip ? (clip.title ?? clip.itemTitle ?? "Clip") : null;
	const source = clip
		? clip.showTitle
			? [clip.showTitle, clip.episodeCode, clip.itemTitle]
					.filter(Boolean)
					.join(" · ")
			: clip.title
				? clip.itemTitle
				: null
		: null;

	return (
		<div className="w-full h-full overflow-y-auto flex items-center justify-center p-4">
			{error ? (
				<div className="max-w-md w-full bg-card text-card-foreground border border-border rounded-xl shadow-2xl p-6 text-center space-y-4">
					<AlertCircle className="w-10 h-10 text-destructive mx-auto" />
					<p className="text-sm">{error}</p>
				</div>
			) : !clip ? (
				<Loader2 className="w-12 h-12 text-white animate-spin" />
			) : (
				<div className="w-full space-y-3" style={{ maxWidth: 1280 }}>
					<div className="text-white">
						<p className="flex items-center gap-2 text-sm text-white/70">
							<Scissors className="w-4 h-4" />
							Clip
						</p>
						<h1 className="text-xl font-semibold">{heading}</h1>
						{source && (
							<p className="text-sm text-white/80">{source}</p>
						)}
					</div>
					{clip.fileUrl ? (
						<video
							src={clip.fileUrl}
							controls
							autoPlay
							playsInline
							className="w-full rounded-xl shadow-2xl"
							style={{
								maxHeight: "75vh",
								backgroundColor: "#000",
							}}
						/>
					) : clip.status === "failed" ? (
						<p className="flex items-center gap-2 text-white/80">
							<AlertCircle className="w-5 h-5 text-destructive" />
							This clip could not be cut.
						</p>
					) : (
						<p className="flex items-center gap-2 text-white/80">
							<Loader2 className="w-5 h-5 animate-spin" />
							The clip is still being cut. Open the link again in
							a moment.
						</p>
					)}
				</div>
			)}
		</div>
	);
}
