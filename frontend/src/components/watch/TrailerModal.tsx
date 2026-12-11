"use client";

import { X } from "lucide-react";
import { useModalDismiss } from "@/hooks/useModalDismiss";

// Plays a YouTube trailer in a dialog. Escape, Back and a click outside close it.
export default function TrailerModal({
	trailerKey,
	title,
	onClose,
}: {
	trailerKey: string;
	title: string;
	onClose: () => void;
}) {
	const backdropProps = useModalDismiss({
		onClose,
		closeOnOutsideClick: true,
	});
	return (
		<div
			className="fixed inset-0 z-[60] bg-black/80 backdrop-blur-sm flex items-center justify-center p-4"
			{...backdropProps}
		>
			<div
				role="dialog"
				aria-modal="true"
				aria-label={`Trailer for ${title}`}
				className="relative w-full"
				style={{ maxWidth: 1280 }}
			>
				<button
					type="button"
					onClick={onClose}
					data-spatial-default
					autoFocus
					className="watch-focus absolute right-0 p-2 rounded-full bg-card text-foreground hover:bg-accent transition cursor-pointer"
					style={{ top: -52 }}
					aria-label="Close trailer"
				>
					<X className="w-6 h-6" />
				</button>
				<div
					className="w-full overflow-hidden rounded-xl bg-black shadow-2xl"
					style={{ aspectRatio: "16 / 9" }}
				>
					<iframe
						src={`https://www.youtube-nocookie.com/embed/${encodeURIComponent(trailerKey)}?autoplay=1&rel=0`}
						title={`Trailer for ${title}`}
						allow="autoplay; encrypted-media; picture-in-picture; fullscreen"
						allowFullScreen
						className="w-full h-full"
						style={{ border: 0 }}
					/>
				</div>
			</div>
		</div>
	);
}
