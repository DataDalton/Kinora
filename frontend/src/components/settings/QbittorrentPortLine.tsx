"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ExternalLink } from "lucide-react";
import { getGluetunStatus } from "@/lib/api/downloads";
import {
	PortReachabilityBadge,
	PortReachabilityReason,
} from "@/components/PortReachabilityBadge";

// The VPN forwarded port qBittorrent listens on and whether it works from outside, with a link
// to where the port is set. Shows nothing when Kinora does not manage a VPN.
export default function QbittorrentPortLine() {
	const { data: status } = useQuery({
		queryKey: ["gluetun-status"],
		queryFn: getGluetunStatus,
		refetchInterval: 15000,
	});
	if (!status?.configured) return null;
	const port = status.qbittorrent_port;

	return (
		<div className="mt-3 pt-3 border-t border-border text-sm">
			<div className="flex flex-wrap items-center gap-2">
				<span className="text-muted-foreground">Forwarded port:</span>
				<span className="font-mono">{port?.port ?? "Not set"}</span>
				<PortReachabilityBadge status={port} />
				<Link
					href="/downloads/settings?section=vpn"
					className="inline-flex items-center gap-1 text-primary hover:underline"
				>
					{status.port_forwarding_mode === "automatic"
						? "VPN settings"
						: "Change"}
					<ExternalLink className="w-3 h-3" />
				</Link>
			</div>
			<PortReachabilityReason status={port} />
		</div>
	);
}
