import { CheckCircle, Loader2, XCircle } from "lucide-react";
import type { PortReachability, PortState } from "@/types/downloads";

const BADGES: Record<PortState, { label: string; className: string }> = {
	reachable: {
		label: "Reachable",
		className: "bg-green-500/20 text-green-500",
	},
	not_forwarded: {
		label: "Not forwarded",
		className: "bg-destructive/10 text-destructive",
	},
	blocked: {
		label: "Blocked",
		className: "bg-destructive/10 text-destructive",
	},
	checking: {
		label: "Checking",
		className: "bg-muted text-muted-foreground",
	},
};

// Whether a forwarded port works from outside, as a badge beside the port's label.
export function PortReachabilityBadge({
	status,
}: {
	status?: PortReachability | null;
}) {
	if (!status?.state) return null;
	const badge = BADGES[status.state];
	const Icon =
		status.state === "reachable"
			? CheckCircle
			: status.state === "checking"
				? Loader2
				: XCircle;
	return (
		<span
			className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs whitespace-nowrap ${badge.className}`}
		>
			<Icon
				className={`w-3 h-3 ${status.state === "checking" ? "animate-spin" : ""}`}
			/>
			{badge.label}
		</span>
	);
}

// The reason a forwarded port does not work, under its field.
export function PortReachabilityReason({
	status,
}: {
	status?: PortReachability | null;
}) {
	if (!status?.error) return null;
	return (
		<p className="flex items-center gap-1 text-xs text-destructive mt-1">
			<XCircle className="w-3 h-3 shrink-0" />
			{status.error}
		</p>
	);
}
