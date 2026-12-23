"use client";

import { useState, type CSSProperties, type ReactNode } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarClock, Loader2, Trash2 } from "lucide-react";
import { apiErrorMessage } from "@/lib/apiError";
import {
	DISCOVERY_QUERY_KEY,
	getCatchupPlan,
	getSimilar,
	personHref,
	removeCatchupPlan,
	saveCatchupPlan,
	type CatchupPlan,
	type SeriesMediaType,
} from "@/lib/api/discovery";
import { WATCH_QUERY_KEY, type WatchDetail } from "@/lib/api/watch";
import WatchCard, { cardVariantFor } from "./WatchCard";
import ScrollRow from "./ScrollRow";

const smallButton =
	"watch-focus inline-flex items-center gap-2 px-3 py-1.5 rounded-lg bg-muted text-sm font-medium hover:bg-accent transition cursor-pointer disabled:opacity-50";
const primarySmall =
	"watch-focus inline-flex items-center gap-2 px-3 py-1.5 rounded-lg bg-primary text-primary-foreground text-sm font-medium hover:opacity-90 transition cursor-pointer disabled:opacity-50";

// "Tuesday, March 4" from an ISO date.
export function formatPlanDate(iso: string | null): string {
	if (!iso) return "";
	const [year, month, day] = iso.split("-").map(Number);
	return new Date(year, month - 1, day).toLocaleDateString(undefined, {
		weekday: "long",
		month: "long",
		day: "numeric",
	});
}

export function planSummary(plan: CatchupPlan): string {
	if (plan.done) return "All caught up.";
	const episodes =
		plan.episodesLeft === 1 ? "1 episode" : `${plan.episodesLeft} episodes`;
	if (!plan.daysLeft || plan.daysLeft <= 0)
		return `${episodes} left to watch.`;
	const perDay =
		plan.perDay === 1 ? "1 episode a day" : `${plan.perDay} episodes a day`;
	return `${episodes} left, about ${perDay}.`;
}

function CatchupPlanner({
	seriesType,
	seriesId,
}: {
	seriesType: SeriesMediaType;
	seriesId: number;
}) {
	const queryClient = useQueryClient();
	const key = [DISCOVERY_QUERY_KEY, "catchup", seriesType, seriesId];
	const { data: plan } = useQuery({
		queryKey: key,
		queryFn: () => getCatchupPlan(seriesType, seriesId),
		staleTime: 60_000,
	});
	const [date, setDate] = useState<string | null>(null);
	const refresh = (next?: CatchupPlan) => {
		if (next) queryClient.setQueryData(key, next);
		else void queryClient.invalidateQueries({ queryKey: key });
		void queryClient.invalidateQueries({
			queryKey: [DISCOVERY_QUERY_KEY, "catchup-plans"],
		});
		void queryClient.invalidateQueries({
			queryKey: [WATCH_QUERY_KEY, "home"],
		});
	};
	const save = useMutation({
		meta: { inlineError: true },
		mutationFn: () =>
			saveCatchupPlan(
				seriesType,
				seriesId,
				date ?? plan?.targetDate ?? null,
			),
		onSuccess: (next) => refresh(next),
	});
	const remove = useMutation({
		meta: { inlineError: true },
		mutationFn: () => removeCatchupPlan(seriesType, seriesId),
		onSuccess: () => refresh(),
	});

	if (!plan) return null;
	// Without a plan, the planner shows only when a new season is on the calendar and episodes are left.
	if (!plan.planned && (!plan.premiere || plan.done)) return null;
	const target = date ?? plan.targetDate ?? "";
	const premiere = plan.premiere;

	return (
		<section
			aria-label="Catch-up plan"
			className="mt-4 p-4 rounded-xl bg-black/60 backdrop-blur-sm text-white space-y-2"
			style={{ maxWidth: 560 }}
		>
			<p className="font-semibold inline-flex items-center gap-2">
				<CalendarClock className="w-5 h-5" />
				{premiere
					? `Season ${premiere.season} starts ${formatPlanDate(premiere.date)}`
					: "Catch-up plan"}
			</p>
			<p className="text-sm text-white/80">{planSummary(plan)}</p>
			{plan.planned && plan.dueToday > 0 && (
				<p className="text-sm text-white/80">
					{plan.dueToday === 1
						? "1 episode due today."
						: `${plan.dueToday} episodes due today.`}
				</p>
			)}
			<div className="flex flex-wrap items-center gap-2">
				<label className="text-sm text-white/80" htmlFor="catchup-date">
					Finish by
				</label>
				<input
					id="catchup-date"
					type="date"
					value={target}
					onChange={(event) => setDate(event.target.value || null)}
					className="watch-focus px-3 py-1.5 rounded-lg bg-background border border-border text-foreground text-sm"
				/>
				<button
					type="button"
					onClick={() => save.mutate()}
					disabled={save.isPending || !target}
					className={primarySmall}
				>
					{save.isPending && (
						<Loader2 className="w-4 h-4 animate-spin" />
					)}
					{plan.planned ? "Update plan" : "Plan catch-up"}
				</button>
				{plan.planned && (
					<button
						type="button"
						onClick={() => remove.mutate()}
						disabled={remove.isPending}
						className={smallButton}
						aria-label="Remove catch-up plan"
					>
						<Trash2 className="w-4 h-4" />
						Remove
					</button>
				)}
			</div>
			{(save.isError || remove.isError) && (
				<p className="text-sm text-destructive" role="alert">
					{apiErrorMessage(
						save.error ?? remove.error,
						"The plan did not change.",
					)}
				</p>
			)}
		</section>
	);
}

// The catch-up planner of a show or anime, under the play buttons of a detail page. The Up
// Later button sits in the row of play buttons.
export default function DiscoveryDetailExtras({
	detail,
}: {
	detail: WatchDetail;
}) {
	if (detail.mediaType !== "show" && detail.mediaType !== "anime")
		return null;
	return (
		<div className="mt-3">
			<CatchupPlanner
				seriesType={detail.mediaType as SeriesMediaType}
				seriesId={detail.id}
			/>
		</div>
	);
}

// Titles of the library like this one, worked out on the server.
export function MoreLikeThis({ detail }: { detail: WatchDetail }) {
	const video =
		detail.mediaType === "movie" ||
		detail.mediaType === "show" ||
		detail.mediaType === "anime";
	const { data } = useQuery({
		queryKey: [DISCOVERY_QUERY_KEY, "similar", detail.mediaType, detail.id],
		queryFn: () =>
			getSimilar(
				detail.mediaType as "movie" | "show" | "anime",
				detail.id,
			),
		enabled: video,
		staleTime: 5 * 60_000,
	});
	if (!video || !data || data.length === 0) return null;
	return (
		<section aria-label="More like this" className="space-y-3">
			<h2 className="text-2xl font-semibold">More Like This</h2>
			<ScrollRow
				label="More like this"
				itemCount={data.length}
				className="flex gap-3 overflow-x-auto py-2"
			>
				{data.map((card) => (
					<WatchCard
						key={`${card.mediaType}:${card.id}`}
						card={card}
						variant={cardVariantFor(card)}
						siblings={data}
					/>
				))}
			</ScrollRow>
		</section>
	);
}

// A cast member of a detail page, linking to their person page when their id is known.
export function PersonLink({
	mediaType,
	personId,
	className,
	style,
	children,
}: {
	mediaType: string;
	personId: number | null | undefined;
	className?: string;
	style?: CSSProperties;
	children: ReactNode;
}) {
	const href = personHref(mediaType, personId);
	if (!href)
		return (
			<div className={className} style={style}>
				{children}
			</div>
		);
	return (
		<Link
			href={href}
			prefetch={false}
			className={`watch-focus rounded-xl ${className ?? ""}`}
			style={style}
		>
			{children}
		</Link>
	);
}
