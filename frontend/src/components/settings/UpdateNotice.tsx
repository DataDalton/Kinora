"use client";

import Image from "next/image";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { format, parseISO } from "date-fns";
import {
	AlertCircle,
	ArrowUpCircle,
	Check,
	CheckCircle,
	Copy,
	ExternalLink,
} from "lucide-react";
import { api } from "@/lib/api";

interface VersionStatus {
	version: string;
	latest?: string | null;
	updateAvailable?: boolean;
	releaseUrl?: string | null;
	releasesUrl?: string;
	publishedAt?: string | null;
	notes?: string | null;
	checked?: boolean;
}

// The commands that move a compose install to the newest images.
const UPDATE_COMMAND = "docker compose pull && docker compose up -d";

// Whether a newer release exists. Accounts that may not see releases get no answer.
function VersionState({ status }: { status: VersionStatus }) {
	if (status.checked === false)
		return (
			<div className="flex items-center gap-2 text-yellow-500">
				<AlertCircle className="w-5 h-5" />
				<span className="text-sm font-medium">
					Couldn&apos;t check for updates
				</span>
			</div>
		);
	if (!status.latest) return null;
	return status.updateAvailable ? (
		<div className="flex items-center gap-2 text-primary">
			<ArrowUpCircle className="w-5 h-5" />
			<span className="text-sm font-medium">
				{status.latest} is available
			</span>
		</div>
	) : (
		<div className="flex items-center gap-2 text-green-500">
			<CheckCircle className="w-5 h-5" />
			<span className="text-sm font-medium">Up to date</span>
		</div>
	);
}

// The running version and, for administrators, the newest release with its notes and the
// command that installs it.
export default function UpdateNotice() {
	const [copied, setCopied] = useState(false);
	const { data } = useQuery({
		queryKey: ["system-version"],
		queryFn: async () =>
			(await api.get<VersionStatus>("/system/status/version")).data,
		staleTime: 10 * 60 * 1000,
	});

	if (!data) return null;

	const copyCommand = async () => {
		try {
			await navigator.clipboard.writeText(UPDATE_COMMAND);
			setCopied(true);
			setTimeout(() => setCopied(false), 2000);
		} catch {
			setCopied(false);
		}
	};

	const updateAvailable = Boolean(data.updateAvailable && data.latest);

	return (
		<section
			className={`bg-card border rounded-lg p-6 mb-8 ${updateAvailable ? "border-primary/40" : "border-border"}`}
		>
			<div className="flex flex-wrap items-center justify-between gap-4">
				<div className="flex items-center gap-4 min-w-0">
					<Image
						src="/icons/icon-192.png"
						alt=""
						width={56}
						height={56}
						className="rounded-xl shrink-0"
					/>
					<div className="min-w-0">
						<h2 className="text-2xl font-bold">
							Kinora {data.version}
						</h2>
						<p className="text-sm text-muted-foreground">
							The version this server runs
						</p>
					</div>
				</div>
				<VersionState status={data} />
			</div>

			{updateAvailable && (
				<div className="mt-6 pt-6 border-t border-border">
					<h3 className="font-semibold">
						What&apos;s in {data.latest}
					</h3>
					{data.publishedAt && (
						<p className="text-sm text-muted-foreground mt-0.5">
							Released {format(parseISO(data.publishedAt), "PPP")}
						</p>
					)}
					{data.notes && (
						<pre className="mt-3 max-h-48 overflow-y-auto whitespace-pre-wrap break-words text-xs bg-background/60 border border-border rounded-lg p-3">
							{data.notes}
						</pre>
					)}
					<div className="mt-3 text-sm">
						Update by running this in the folder with
						docker-compose.yml:
					</div>
					<div className="mt-1.5 flex items-center gap-2">
						<code className="min-w-0 flex-1 overflow-x-auto whitespace-nowrap text-xs bg-background/60 border border-border rounded-lg px-3 py-2">
							{UPDATE_COMMAND}
						</code>
						<button
							type="button"
							onClick={copyCommand}
							aria-label="Copy the update command"
							className="p-2 rounded-lg hover:bg-muted transition cursor-pointer"
						>
							{copied ? (
								<Check className="w-4 h-4 text-green-500" />
							) : (
								<Copy className="w-4 h-4" />
							)}
						</button>
					</div>
					{data.releaseUrl && (
						<a
							href={data.releaseUrl}
							target="_blank"
							rel="noreferrer"
							className="inline-flex items-center gap-1.5 mt-3 text-sm text-primary hover:underline"
						>
							Release notes on GitHub
							<ExternalLink className="w-3.5 h-3.5" />
						</a>
					)}
				</div>
			)}
		</section>
	);
}
