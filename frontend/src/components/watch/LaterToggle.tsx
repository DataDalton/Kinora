"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bookmark, BookmarkCheck, Loader2 } from "lucide-react";
import { apiErrorMessage } from "@/lib/apiError";
import {
	addLater,
	DISCOVERY_QUERY_KEY,
	getLaterState,
	removeLater,
	type LaterRef,
} from "@/lib/api/discovery";
import { WATCH_QUERY_KEY } from "@/lib/api/watch";

const heroButton =
	"watch-focus inline-flex items-center gap-2 px-5 py-3 rounded-lg bg-white/10 text-white font-semibold hover:bg-white/20 transition cursor-pointer disabled:opacity-50 backdrop-blur-sm";
const compactButton =
	"watch-focus mt-2 w-full inline-flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-muted text-sm font-medium hover:bg-accent transition cursor-pointer disabled:opacity-50";

// Adds a title to the profile's Up Later list or takes it off.
export default function LaterToggle({
	item,
	compact = false,
}: {
	item: LaterRef;
	compact?: boolean;
}) {
	const queryClient = useQueryClient();
	const key = [
		DISCOVERY_QUERY_KEY,
		"later-state",
		item.mediaType,
		item.id ?? null,
		item.externalId ?? null,
	];
	const state = useQuery({
		queryKey: key,
		queryFn: () => getLaterState(item),
		staleTime: 30_000,
	});
	const listed = state.data === true;
	const toggle = useMutation({
		meta: { inlineError: true },
		mutationFn: async () => {
			if (listed) await removeLater(item);
			else await addLater(item);
			return !listed;
		},
		onSuccess: (next) => {
			queryClient.setQueryData(key, next);
			void queryClient.invalidateQueries({
				queryKey: [DISCOVERY_QUERY_KEY, "later"],
			});
			void queryClient.invalidateQueries({
				queryKey: [WATCH_QUERY_KEY, "home"],
			});
		},
	});
	const title = item.title ? ` ${item.title}` : "";
	const Icon = listed ? BookmarkCheck : Bookmark;
	return (
		<span className={compact ? "block" : "inline-flex flex-col gap-1"}>
			<button
				type="button"
				onClick={() => toggle.mutate()}
				disabled={state.isPending || toggle.isPending}
				className={compact ? compactButton : heroButton}
				aria-pressed={listed}
				aria-label={
					listed
						? `Remove${title} from Up Later`
						: `Add${title} to Up Later`
				}
			>
				{toggle.isPending ? (
					<Loader2 className="w-4 h-4 animate-spin" />
				) : (
					<Icon className={compact ? "w-4 h-4" : "w-5 h-5"} />
				)}
				{listed ? "On Up Later" : "Up Later"}
			</button>
			{toggle.isError && (
				<span className="text-sm text-destructive" role="alert">
					{apiErrorMessage(toggle.error, "Up Later did not change.")}
				</span>
			)}
		</span>
	);
}
