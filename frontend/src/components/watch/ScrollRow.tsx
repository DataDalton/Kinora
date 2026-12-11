"use client";

import {
	useEffect,
	useRef,
	useState,
	type CSSProperties,
	type ReactNode,
	type RefObject,
} from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";

// Whether a row can scroll back or forward from where it is. Read again on scroll, on resize
// and when the number of items changes.
export function useScrollEdges(
	scrollerRef: RefObject<HTMLDivElement | null>,
	itemCount: number,
): { back: boolean; forward: boolean } {
	const [edges, setEdges] = useState({ back: false, forward: false });
	useEffect(() => {
		const scroller = scrollerRef.current;
		if (!scroller) return;
		const update = () => {
			const end = scroller.scrollWidth - scroller.clientWidth;
			const back = scroller.scrollLeft > 1;
			const forward = scroller.scrollLeft < end - 1;
			setEdges((current) =>
				current.back === back && current.forward === forward
					? current
					: { back, forward },
			);
		};
		update();
		scroller.addEventListener("scroll", update, { passive: true });
		const observer =
			typeof ResizeObserver === "undefined"
				? null
				: new ResizeObserver(update);
		observer?.observe(scroller);
		return () => {
			scroller.removeEventListener("scroll", update);
			observer?.disconnect();
		};
	}, [scrollerRef, itemCount]);
	return edges;
}

interface ScrollRowProps {
	// Names the row in the arrow labels, such as "Cast".
	label: string;
	// Number of items, so the edges are read again when the row grows.
	itemCount: number;
	// Classes of the scrolling element, which always gets watch-row as well.
	className?: string;
	style?: CSSProperties;
	rowId?: string;
	// The scrolling element, for callers that watch it themselves.
	scrollerRef?: RefObject<HTMLDivElement | null>;
	children: ReactNode;
}

// A Watch mode row that scrolls sideways. The wheel, touch and remote focus scroll it as
// before. With a mouse, arrow buttons appear at the row's ends on hover while there is more
// to see that way, and the cut off end fades out.
export default function ScrollRow({
	label,
	itemCount,
	className = "",
	style,
	rowId,
	scrollerRef,
	children,
}: ScrollRowProps) {
	const ownRef = useRef<HTMLDivElement>(null);
	const ref = scrollerRef ?? ownRef;
	const edges = useScrollEdges(ref, itemCount);

	const scrollBy = (direction: 1 | -1) => {
		const scroller = ref.current;
		if (!scroller) return;
		scroller.scrollBy({
			left: direction * scroller.clientWidth * 0.8,
			behavior: "smooth",
		});
	};

	return (
		<div
			className="watch-scroll"
			data-edge-back={edges.back ? "" : undefined}
			data-edge-forward={edges.forward ? "" : undefined}
		>
			<div
				ref={ref}
				className={`watch-row ${className}`}
				style={style}
				data-row-id={rowId}
			>
				{children}
			</div>
			{/* Mouse only. Remotes and keyboards move focus through the cards instead. */}
			{edges.back && (
				<button
					type="button"
					onClick={() => scrollBy(-1)}
					className="watch-scroll-arrow watch-scroll-back cursor-pointer"
					aria-label={`Scroll ${label} back`}
					tabIndex={-1}
					data-spatial-skip
				>
					<ChevronLeft className="w-6 h-6" />
				</button>
			)}
			{edges.forward && (
				<button
					type="button"
					onClick={() => scrollBy(1)}
					className="watch-scroll-arrow watch-scroll-forward cursor-pointer"
					aria-label={`Scroll ${label} forward`}
					tabIndex={-1}
					data-spatial-skip
				>
					<ChevronRight className="w-6 h-6" />
				</button>
			)}
		</div>
	);
}
