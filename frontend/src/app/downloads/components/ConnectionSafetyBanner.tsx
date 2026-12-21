"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
	ShieldCheck,
	ShieldAlert,
	ShieldX,
	RefreshCw,
	Power,
	Plug,
	Lock,
	Unlock,
} from "lucide-react";
import { useToast } from "@/components/toast/ToastProvider";
import MaskedValue from "@/components/MaskedValue";
import {
	getConnectionSafety,
	getGluetunStatus,
	gluetunControl,
	gluetunSyncPort,
} from "@/lib/api/downloads";
import { withCleanup } from "@/lib/withCleanup";

interface Props {
	canControl: boolean;
}

const SEVERITY_STYLES: Record<string, string> = {
	ok: "bg-green-500/10 border-green-500/30 text-green-600",
	warn: "bg-amber-500/10 border-amber-500/30 text-amber-600",
	error: "bg-red-500/10 border-red-500/30 text-red-600",
};

export default function ConnectionSafetyBanner({ canControl }: Props) {
	const toast = useToast();
	const [busy, setBusy] = useState(false);

	const { data: safety, refetch: refetchSafety } = useQuery({
		queryKey: ["connection-safety"],
		queryFn: getConnectionSafety,
		refetchInterval: 15000,
	});

	const { data: gluetun, refetch: refetchGluetun } = useQuery({
		queryKey: ["gluetun-status"],
		queryFn: getGluetunStatus,
		refetchInterval: 15000,
	});

	if (!safety) return null;

	const severity = safety.severity || "warn";
	const Icon =
		severity === "ok"
			? ShieldCheck
			: severity === "error"
				? ShieldX
				: ShieldAlert;

	// A failed VPN control leaves the connection in a state the user has to resolve,
	// so its toast stays until dismissed.
	const runControl = async (
		fn: () => Promise<unknown>,
		successTitle: string,
		failureTitle: string,
	) => {
		if (busy) return;
		setBusy(true);
		await withCleanup(
			async () => {
				try {
					await fn();
					toast.success(successTitle);
					refetchSafety();
					refetchGluetun();
				} catch (err: unknown) {
					toast.error(failureTitle, {
						description:
							err instanceof Error ? err.message : undefined,
						persistent: true,
					});
				}
			},
			() => {
				setBusy(false);
			},
		);
	};

	return (
		<div
			className={`rounded-lg border p-4 mb-6 ${SEVERITY_STYLES[severity]}`}
		>
			<div className="flex items-start justify-between gap-4 flex-wrap">
				<div className="flex items-start gap-3">
					<Icon className="w-5 h-5 mt-0.5 flex-shrink-0" />
					<div>
						<p className="font-medium text-sm">{safety.message}</p>
						<div className="flex gap-4 text-xs mt-1 flex-wrap text-foreground/70">
							{safety.client_public_ip && (
								<span className="inline-flex items-center gap-1">
									Exit IP:
									<MaskedValue
										value={safety.client_public_ip}
										label="exit IP"
										valueClassName=""
										buttonClassName="p-0.5 rounded hover:bg-current/10 cursor-pointer"
									/>
								</span>
							)}
							{safety.country && (
								<span>
									{safety.city ? `${safety.city}, ` : ""}
									{safety.country}
								</span>
							)}
							{safety.provider && <span>{safety.provider}</span>}
							{typeof safety.forwarded_port === "number" &&
								safety.forwarded_port > 0 && (
									<span>
										Forwarded port: {safety.forwarded_port}
									</span>
								)}
						</div>
						{safety.kinora_public_ip && (
							<div className="inline-flex items-center gap-1 text-xs mt-1 text-foreground/70">
								Kinora IP:
								<MaskedValue
									value={safety.kinora_public_ip}
									label="Kinora IP"
									valueClassName=""
									buttonClassName="p-0.5 rounded hover:bg-current/10 cursor-pointer"
								/>
							</div>
						)}
						{typeof safety.interface_bound === "boolean" && (
							<div className="mt-1.5 text-xs">
								{safety.interface_bound ? (
									<span className="inline-flex items-center gap-1 text-green-600 dark:text-green-400 font-medium">
										<Lock className="w-3.5 h-3.5" />
										qBittorrent bound to{" "}
										{safety.client_interface ||
											"the VPN interface"}
									</span>
								) : (
									<span className="inline-flex items-center gap-1 text-amber-600 dark:text-amber-400 font-medium">
										<Unlock className="w-3.5 h-3.5" />
										qBittorrent is not interface-bound
										(protected by the VPN kill switch only)
									</span>
								)}
							</div>
						)}
					</div>
				</div>

				{canControl && gluetun?.configured && (
					<div className="flex gap-2 flex-wrap">
						<button
							onClick={() =>
								runControl(
									() => gluetunControl("restart"),
									"Reconnecting VPN",
									"Couldn't reconnect VPN",
								)
							}
							disabled={busy}
							className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-current/30 hover:bg-current/10 text-xs cursor-pointer disabled:opacity-50"
						>
							<RefreshCw className="w-3.5 h-3.5" /> Reconnect
						</button>
						<button
							onClick={() =>
								runControl(
									() =>
										gluetunControl(
											gluetun.running ? "stop" : "start",
										),
									gluetun.running
										? "Stopping VPN"
										: "Starting VPN",
									gluetun.running
										? "Couldn't stop VPN"
										: "Couldn't start VPN",
								)
							}
							disabled={busy}
							className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-current/30 hover:bg-current/10 text-xs cursor-pointer disabled:opacity-50"
						>
							<Power className="w-3.5 h-3.5" />{" "}
							{gluetun.running ? "Stop" : "Start"}
						</button>
						<button
							onClick={() =>
								runControl(
									gluetunSyncPort,
									"Synced forwarded port",
									"Couldn't sync forwarded port",
								)
							}
							disabled={busy}
							className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-current/30 hover:bg-current/10 text-xs cursor-pointer disabled:opacity-50"
						>
							<Plug className="w-3.5 h-3.5" /> Sync port
						</button>
					</div>
				)}
			</div>
		</div>
	);
}
