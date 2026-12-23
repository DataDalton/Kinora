"use client";

import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, ChevronRight, Wrench } from "lucide-react";
import { usePermissions } from "@/contexts/PermissionContext";
import {
	finishSetupIfReady,
	getSetupStatus,
	SETUP_STATUS_KEY,
	type SetupStatus,
} from "@/lib/api/setup";

const STEPS: {
	field: "has_download_client" | "has_tmdb_key" | "has_root_folders";
	label: string;
	description: string;
	section: string;
}[] = [
	{
		field: "has_tmdb_key",
		label: "Add a TMDB key",
		description:
			"Movie and show details, posters and search come from TMDB.",
		section: "api-keys",
	},
	{
		field: "has_download_client",
		label: "Connect a download client",
		description: "Kinora hands downloads to it.",
		section: "download-clients",
	},
	{
		field: "has_root_folders",
		label: "Choose your library folders",
		description: "Each library needs a folder to keep its files in.",
		section: "root-folders",
	},
];

// What is left of setup, shown to administrators until it is finished.
export default function SetupCard() {
	const { isAdmin } = usePermissions();
	const queryClient = useQueryClient();
	const { data: status } = useQuery<SetupStatus>({
		queryKey: SETUP_STATUS_KEY,
		queryFn: getSetupStatus,
		enabled: isAdmin,
		// Steps are done on other pages, so coming back checks again.
		staleTime: 0,
	});
	const finish = useMutation({
		meta: {
			successMessage: "Setup finished",
			errorTitle: "Couldn't finish setup",
		},
		mutationFn: () => finishSetupIfReady(queryClient),
	});

	if (!isAdmin || !status || status.is_finished) return null;

	return (
		<section
			aria-label="Finish setup"
			className="bg-card text-card-foreground rounded-lg shadow border-2 border-primary/50 p-6 mb-8"
		>
			<div className="flex flex-wrap items-center gap-3 mb-4">
				<Wrench className="w-6 h-6 text-primary shrink-0" />
				<div className="flex-1 min-w-0">
					<h2 className="text-xl font-bold">Finish setup</h2>
					<p className="text-sm text-muted-foreground">
						{status.is_setup_complete
							? "Everything is in place. Finishing adds your first media profile and the default settings."
							: "A few things are missing before Kinora can find and download titles."}
					</p>
				</div>
				{status.is_setup_complete && (
					<button
						type="button"
						onClick={() => finish.mutate()}
						disabled={finish.isPending}
						className="px-6 py-3 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer disabled:opacity-50"
					>
						{finish.isPending ? "Finishing..." : "Finish Setup"}
					</button>
				)}
			</div>
			<ul className="space-y-2">
				{STEPS.map((step) =>
					status[step.field] ? (
						<li
							key={step.field}
							className="flex items-center gap-3 p-3 rounded-lg bg-muted/50 text-muted-foreground"
						>
							<Check className="w-5 h-5 text-green-500 shrink-0" />
							<span className="text-sm font-medium">
								{step.label}
							</span>
							<span className="ml-auto text-xs">Done</span>
						</li>
					) : (
						<li key={step.field}>
							<Link
								href={`/settings?section=${step.section}`}
								className="flex items-center gap-3 p-3 rounded-lg bg-muted/50 hover:bg-accent transition"
							>
								<span className="w-5 h-5 rounded-full border-2 border-primary shrink-0" />
								<span className="flex-1 min-w-0">
									<span className="block text-sm font-medium">
										{step.label}
									</span>
									<span className="block text-xs text-muted-foreground">
										{step.description}
									</span>
								</span>
								<ChevronRight className="w-5 h-5 text-muted-foreground shrink-0" />
							</Link>
						</li>
					),
				)}
			</ul>
		</section>
	);
}
