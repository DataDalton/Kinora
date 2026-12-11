import { Activity, Pause } from "lucide-react";
import type { BackgroundWorkState } from "@/lib/api/backgroundWork";

// The live state of background work, read only. Viewers always come first, so the line reads
// paused while they need the server.
export default function BackgroundWorkStatus({
	state,
}: {
	state: BackgroundWorkState;
}) {
	const Icon = state.paused ? Pause : Activity;
	return (
		<p className="text-sm flex items-center gap-2" aria-live="polite">
			<Icon
				className={`w-4 h-4 shrink-0 ${state.paused ? "text-amber-600" : "text-green-600"}`}
			/>
			{state.summary}
		</p>
	);
}
