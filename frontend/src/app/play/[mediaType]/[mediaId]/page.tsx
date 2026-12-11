"use client";

import { Suspense } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { AlertCircle, ArrowLeft, Loader2 } from "lucide-react";
import VideoPlayer from "@/components/player/VideoPlayer";
import PartyPlayRoute from "@/components/party/PartyPlayRoute";
import type { SessionMediaType } from "@/lib/api/playback";
import { queuedNext } from "@/lib/playback/videoQueue";

const PLAYABLE_TYPES: SessionMediaType[] = [
	"movie",
	"episode",
	"anime_episode",
	"track",
	"extra",
];

// A non-negative number from the address, or undefined when it is absent or invalid.
function numberParam(value: string | null): number | undefined {
	if (value === null || value.trim() === "") return undefined;
	const parsed = Number(value);
	return Number.isFinite(parsed) && parsed >= 0 ? parsed : undefined;
}

function PlayRoute() {
	const params = useParams();
	const searchParams = useSearchParams();
	const router = useRouter();
	const mediaType = String(params.mediaType) as SessionMediaType;
	const mediaId = Number(params.mediaId);
	const startOverride = numberParam(searchParams.get("t"));
	const fileParam = numberParam(searchParams.get("file"));
	const fileId = fileParam !== undefined ? Math.floor(fileParam) : undefined;
	// A video started from a shuffled list carries queue=1, and the queue decides what plays next.
	const fromQueue = searchParams.get("queue") === "1";
	const queueNext = fromQueue ? queuedNext(mediaType, mediaId) : null;
	// A watch party plays its own item, so its route joins the party first.
	const partyParam = numberParam(searchParams.get("party"));
	// downloading=1 plays the release while it downloads, for users who turned that on.
	const whileDownloading = searchParams.get("downloading") === "1";

	const exit = () => {
		if (window.history.length > 1) router.back();
		else router.push("/");
	};

	if (!PLAYABLE_TYPES.includes(mediaType) || !Number.isInteger(mediaId)) {
		return (
			<div className="w-full h-full flex items-center justify-center p-6">
				<div className="max-w-md w-full bg-card text-card-foreground border border-border rounded-xl shadow-2xl p-6 text-center space-y-4">
					<AlertCircle className="w-10 h-10 text-destructive mx-auto" />
					<p className="text-sm">
						This address does not point to anything playable.
					</p>
					<button
						onClick={exit}
						className="inline-flex items-center gap-2 px-4 py-2 bg-muted rounded-lg hover:bg-muted/80 transition font-medium cursor-pointer"
					>
						<ArrowLeft className="w-4 h-4" />
						Go back
					</button>
				</div>
			</div>
		);
	}

	if (partyParam !== undefined) {
		return (
			<PartyPlayRoute
				key={`party-${partyParam}`}
				partyId={Math.floor(partyParam)}
				onExit={exit}
			/>
		);
	}

	return (
		<VideoPlayer
			key={`${mediaType}-${mediaId}-${fileId ?? ""}-${startOverride ?? ""}-${whileDownloading}`}
			mediaType={mediaType}
			mediaId={mediaId}
			fileId={fileId}
			startOverride={startOverride}
			whileDownloading={whileDownloading}
			onExit={exit}
			nextOverride={queueNext}
			onPartyStarted={(partyId) =>
				router.replace(`/play/${mediaType}/${mediaId}?party=${partyId}`)
			}
			onNext={(next) =>
				router.replace(
					`/play/${next.mediaType}/${next.mediaId}${queueNext && next.mediaType === queueNext.mediaType && next.mediaId === queueNext.mediaId ? "?queue=1" : ""}`,
				)
			}
		/>
	);
}

export default function PlayPage() {
	return (
		<Suspense
			fallback={
				<div className="w-full h-full flex items-center justify-center">
					<Loader2 className="w-12 h-12 text-white animate-spin" />
				</div>
			}
		>
			<PlayRoute />
		</Suspense>
	);
}
