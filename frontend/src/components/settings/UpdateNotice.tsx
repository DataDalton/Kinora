"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { format, parseISO } from "date-fns";
import { ArrowUpCircle, Check, Copy, ExternalLink } from "lucide-react";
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

	if (!data.updateAvailable || !data.latest) {
		return (
			<p className="text-sm text-muted-foreground mb-4">
				Kinora {data.version}
				{data.checked === false
					? ". GitHub could not be reached to check for a newer release."
					: data.latest === data.version
						? ", the newest release."
						: ""}
			</p>
		);
	}

	return (
		<section className="bg-primary/10 border border-primary/30 rounded-lg p-4 mb-6">
			<div className="flex flex-wrap items-start gap-3">
				<ArrowUpCircle className="w-5 h-5 text-primary shrink-0 mt-0.5" />
				<div className="min-w-0 flex-1">
					<div className="font-medium">
						Kinora {data.latest} is available
					</div>
					<p className="text-sm text-muted-foreground mt-0.5">
						This server runs {data.version}
						{data.publishedAt
							? `. Released ${format(parseISO(data.publishedAt), "PPP")}.`
							: "."}
					</p>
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
			</div>
		</section>
	);
}
