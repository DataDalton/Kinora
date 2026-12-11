"use client";

import { useEffect, useRef, useState } from "react";
import { Film, SkipForward } from "lucide-react";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import type { CinemaTrailer } from "@/lib/api/playerExtras";

const YOUTUBE_ORIGIN = "https://www.youtube-nocookie.com";
// The player state YouTube reports when a video ended.
const YOUTUBE_ENDED = 0;

// Whether a message from the YouTube player says the video ended.
export function trailerEnded(data: unknown): boolean {
	let message: unknown = data;
	if (typeof data === "string") {
		try {
			message = JSON.parse(data);
		} catch {
			return false;
		}
	}
	if (!message || typeof message !== "object") return false;
	const { event, info } = message as { event?: unknown; info?: unknown };
	if (event === "onStateChange") return info === YOUTUBE_ENDED;
	if (event === "infoDelivery" && info && typeof info === "object")
		return (
			(info as { playerState?: unknown }).playerState === YOUTUBE_ENDED
		);
	return false;
}

// Cinema mode. Trailers of unwatched library titles play one after another before a movie,
// each skippable, and Escape skips them all.
export default function CinemaPreroll({
	trailers,
	onDone,
}: {
	trailers: CinemaTrailer[];
	onDone: () => void;
}) {
	const [index, setIndex] = useState(0);
	const frameRef = useRef<HTMLIFrameElement>(null);
	useModalDismiss({ onClose: onDone });
	const trailer = trailers[index] ?? null;
	const next = () => {
		if (index + 1 >= trailers.length) onDone();
		else setIndex(index + 1);
	};
	const nextRef = useRef(next);
	useEffect(() => {
		nextRef.current = next;
	});

	useEffect(() => {
		if (!trailer) return;
		const onMessage = (event: MessageEvent) => {
			if (event.origin !== YOUTUBE_ORIGIN) return;
			if (trailerEnded(event.data)) nextRef.current();
		};
		window.addEventListener("message", onMessage);
		// The embedded player reports its state once it was asked to listen.
		const frame = frameRef.current;
		const listen = () =>
			frame?.contentWindow?.postMessage(
				JSON.stringify({ event: "listening", id: index }),
				YOUTUBE_ORIGIN,
			);
		frame?.addEventListener("load", listen);
		return () => {
			window.removeEventListener("message", onMessage);
			frame?.removeEventListener("load", listen);
		};
	}, [trailer, index]);

	useEffect(() => {
		if (!trailer) onDone();
	}, [trailer, onDone]);
	if (!trailer) return null;

	return (
		<div
			className="absolute inset-0 z-50 flex flex-col items-center justify-center gap-4 p-4"
			style={{ backgroundColor: "#000" }}
			data-testid="cinema-preroll"
		>
			<div
				className="w-full flex items-center justify-between gap-3 text-white"
				style={{ maxWidth: 1280 }}
			>
				<p className="flex items-center gap-2 text-sm text-white/80 min-w-0">
					<Film className="w-4 h-4 shrink-0" />
					<span className="truncate">
						Trailer {index + 1} of {trailers.length},{" "}
						{trailer.title}
					</span>
				</p>
				<div className="flex items-center gap-2 shrink-0">
					{index + 1 < trailers.length && (
						<button
							type="button"
							onClick={next}
							className="px-3 py-2 rounded-lg bg-white/10 text-white hover:bg-white/20 transition text-sm font-medium cursor-pointer"
						>
							Next trailer
						</button>
					)}
					<button
						type="button"
						onClick={onDone}
						autoFocus
						className="flex items-center gap-2 px-3 py-2 rounded-lg bg-white/10 text-white hover:bg-white/20 transition text-sm font-medium cursor-pointer"
					>
						<SkipForward className="w-4 h-4" />
						Skip to the movie
					</button>
				</div>
			</div>
			<div
				className="w-full overflow-hidden rounded-xl bg-black shadow-2xl"
				style={{
					maxWidth: 1280,
					aspectRatio: "16 / 9",
					maxHeight: "80vh",
				}}
			>
				<iframe
					key={`${trailer.trailerKey}-${index}`}
					ref={frameRef}
					src={`${YOUTUBE_ORIGIN}/embed/${encodeURIComponent(trailer.trailerKey)}?autoplay=1&rel=0&enablejsapi=1`}
					title={`Trailer for ${trailer.title}`}
					allow="autoplay; encrypted-media; picture-in-picture; fullscreen"
					className="w-full h-full"
					style={{ border: 0 }}
				/>
			</div>
		</div>
	);
}
