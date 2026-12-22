"use client";

import { useRef } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { X } from "lucide-react";
import { useToast } from "@/components/toast/ToastProvider";
import { apiErrorMessage } from "@/lib/apiError";
import { removeFromContinue } from "@/lib/api/playback";
import { refreshWatchState } from "@/lib/api/watchState";
import { isPlayableMediaType, type WatchCard as Card } from "@/lib/api/watch";
import WatchCard from "./WatchCard";

// The card beside this one in its row, which takes the focus once this one is gone.
function neighbourOf(wrapper: HTMLElement | null): HTMLElement | null {
	const beside =
		wrapper?.nextElementSibling ?? wrapper?.previousElementSibling;
	return beside?.querySelector<HTMLElement>("[data-card-id]") ?? null;
}

// A Continue Watching card with a button that takes it off the row. The item keeps its
// position and is not marked watched, and playing it again puts it back.
export default function ContinueCard({
	card,
	siblings,
}: {
	card: Card;
	siblings?: Card[];
}) {
	const wrapperRef = useRef<HTMLDivElement>(null);
	const queryClient = useQueryClient();
	const toast = useToast();
	const remove = useMutation({
		mutationFn: async () => {
			if (isPlayableMediaType(card.mediaType))
				await removeFromContinue(card.mediaType, card.id);
		},
		onSuccess: () => refreshWatchState(queryClient),
		onError: (error) =>
			toast.error(
				apiErrorMessage(
					error,
					"Could not remove it from Continue Watching",
				),
			),
	});

	const title = card.show?.title ?? card.title;
	// The card leaves at once and comes back if the server refuses.
	const hidden = remove.isPending || remove.isSuccess;

	return (
		<div
			ref={wrapperRef}
			className="watch-continue relative flex-shrink-0"
			style={hidden ? { display: "none" } : undefined}
		>
			<WatchCard card={card} variant="wide" siblings={siblings} />
			<button
				type="button"
				onClick={() => {
					neighbourOf(wrapperRef.current)?.focus({
						preventScroll: true,
					});
					remove.mutate();
				}}
				className="watch-continue-remove watch-focus cursor-pointer"
				aria-label={`Remove ${title} from Continue Watching`}
				title="Remove from Continue Watching"
				data-spatial-skip
			>
				<X className="w-4 h-4" aria-hidden />
			</button>
		</div>
	);
}
