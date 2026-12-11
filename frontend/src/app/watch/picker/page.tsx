"use client";

import { Suspense, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import WatchPicker, {
	filtersFromContext,
	pickContextOf,
} from "@/components/watch/WatchPicker";
import { filtersFromRow } from "@/lib/api/discovery";

// Reads ?row=<quick pick row id>, or ?scope=genre|collection&value=<genre or id>&mediaType=<types>.
function PickerRoute() {
	const router = useRouter();
	const searchParams = useSearchParams();
	const row = searchParams.get("row");
	const context = pickContextOf(
		searchParams.get("scope"),
		searchParams.get("value"),
	);
	const mediaType = searchParams.get("mediaType");
	const initialFilters = row
		? filtersFromRow(row)
		: filtersFromContext(context, mediaType);
	// A new row or context starts the picker over. Clearing the context keeps the other filters.
	const addressKey =
		row ??
		(context ? `${context.scope}:${context.value}:${mediaType}` : null);
	const [key, setKey] = useState(addressKey ?? "");
	if (addressKey !== null && addressKey !== key) setKey(addressKey);
	return (
		<WatchPicker
			key={key}
			initialFilters={initialFilters}
			context={row ? null : context}
			onClearContext={() =>
				router.replace("/watch/picker", { scroll: false })
			}
		/>
	);
}

export default function WatchPickerPage() {
	return (
		<Suspense fallback={null}>
			<PickerRoute />
		</Suspense>
	);
}
