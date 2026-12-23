"use client";

import { useQuery } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import {
	Activity,
	Download,
	Globe,
	KeyRound,
	LayoutDashboard,
	Lightbulb,
	Network,
	Share2,
	Users,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { api } from "@/lib/api";
import PageHeader from "@/components/PageHeader";
import { usePermissions } from "@/contexts/PermissionContext";
import { MeshOverview } from "@/types/mesh";
import MeshNodeCard from "./MeshNodeCard";
import MeshListCard from "./MeshListCard";
import MeshNameCard from "./MeshNameCard";
import MeshSharingCard from "./MeshSharingCard";
import MeshActivityCard from "./MeshActivityCard";
import MeshIdentityCard from "./MeshIdentityCard";
import MeshPreviewCard from "./MeshPreviewCard";
import MeshWorkCard from "./MeshWorkCard";
import MeshDownloadsCard from "./MeshDownloadsCard";
import MeshServingCard from "./MeshServingCard";
import MeshSeedHelpCard from "./MeshSeedHelpCard";
import MeshSuggestionsCard from "./MeshSuggestionsCard";
import MeshBackupCard from "./MeshBackupCard";
import MeshHealthCard from "./MeshHealthCard";
import MeshGlobalCard from "./MeshGlobalCard";
import MeshStateNotice from "./MeshStateNotice";
import {
	MESH_QUERY_KEY,
	MESH_REFRESH_MS,
	errorDetail,
	meshPortProblem,
} from "./meshUtils";

const TABS = [
	{
		id: "overview",
		label: "Overview",
		icon: LayoutDashboard,
		intro: "This node, who is connected, and what is transferring now.",
	},
	{
		id: "meshes",
		label: "Private",
		icon: Users,
		intro: "Create, join and manage the private meshes this instance is in.",
	},
	{
		id: "global",
		label: "Global",
		icon: Globe,
		intro: "The open mesh any Kinora can join without an invite.",
	},
	{
		id: "downloads",
		label: "Downloads",
		icon: Download,
		intro: "Download from members, and let members download from this instance.",
	},
	{
		id: "sharing",
		label: "Sharing",
		icon: Share2,
		intro: "What this instance shares with members, what it uses from them, and a preview of what goes out.",
	},
	{
		id: "work",
		label: "Shared work",
		icon: Network,
		intro: "Split searches and feed checks with members, so each site gets fewer requests.",
	},
	{
		id: "suggestions",
		label: "Suggestions",
		icon: Lightbulb,
		intro: "Uploaders and better releases members point to. Nothing is added or downloaded without a click.",
	},
	{
		id: "key",
		label: "Key and backup",
		icon: KeyRound,
		intro: "The key members know this instance by, the copy of your settings friends keep, and the copies kept for them.",
	},
	{
		id: "activity",
		label: "Activity",
		icon: Activity,
		intro: "The latest things the mesh sent, received, kept private or refused.",
	},
] as const satisfies readonly {
	id: string;
	label: string;
	icon: LucideIcon;
	intro: string;
}[];

type MeshTabId = (typeof TABS)[number]["id"];

const DEFAULT_TAB: MeshTabId = "overview";

// Settings for the Kinora mesh, where instances share facts about torrents with each other.
// Each tab has its own URL, ?section=mesh&tab=<id>, so a refresh or the back button returns to it.
export default function MeshSection() {
	const { hasPermission } = usePermissions();
	const canManage = hasPermission("system.settings");
	const router = useRouter();
	const searchParams = useSearchParams();

	const requestedTab = searchParams.get("tab");
	const activeTab =
		TABS.find((tab) => tab.id === requestedTab) ??
		TABS.find((tab) => tab.id === DEFAULT_TAB)!;

	const selectTab = (id: MeshTabId) => {
		router.push(`/settings?section=mesh&tab=${id}`, { scroll: false });
	};
	// Opens the mesh port field with a note that joining needs it, from a join tried without one.
	const askForPort = () => {
		router.push("/settings?section=mesh&tab=overview&need=port", {
			scroll: false,
		});
	};
	const portRequested = searchParams.get("need") === "port";

	const {
		data: overview,
		isLoading,
		error,
	} = useQuery({
		queryKey: [...MESH_QUERY_KEY, "overview"],
		queryFn: async () => {
			const response = await api.get("/mesh");
			return response.data as MeshOverview;
		},
		enabled: canManage,
		refetchInterval: MESH_REFRESH_MS,
	});

	if (!canManage) return null;

	const renderTab = (data: MeshOverview) => {
		const meshEnabled = data.enabled;
		const portProblem = meshPortProblem(data);
		switch (activeTab.id) {
			case "overview":
				return (
					<>
						<MeshNodeCard
							overview={data}
							portRequested={portRequested}
						/>
						<MeshHealthCard meshEnabled={meshEnabled} />
						<MeshServingCard meshEnabled={meshEnabled} />
					</>
				);
			case "meshes":
				return (
					<>
						<MeshNameCard overview={data} />
						<MeshListCard
							meshes={data.meshes}
							globalOn={data.global_enabled}
							portProblem={portProblem}
							onNeedPort={askForPort}
						/>
					</>
				);
			case "global":
				return (
					<MeshGlobalCard
						meshEnabled={meshEnabled}
						portProblem={portProblem}
						onNeedPort={askForPort}
					/>
				);
			case "downloads":
				return (
					<>
						<MeshDownloadsCard
							modes={data.peers}
							globalModeOptions={data.global_mode_options}
							serve={data.serve}
						/>
						<MeshSeedHelpCard
							serve={data.serve}
							meshEnabled={meshEnabled}
						/>
					</>
				);
			case "sharing":
				return (
					<>
						<MeshSharingCard
							features={data.features}
							switches={data.feature_switches}
						/>
						<MeshPreviewCard meshes={data.meshes} />
					</>
				);
			case "work":
				return (
					<MeshWorkCard
						features={data.features}
						switches={data.feature_switches}
						searchCache={data.search_cache}
					/>
				);
			case "suggestions":
				return <MeshSuggestionsCard meshEnabled={meshEnabled} />;
			case "key":
				return (
					<>
						<MeshIdentityCard overview={data} />
						<MeshBackupCard meshEnabled={meshEnabled} />
					</>
				);
			case "activity":
				return <MeshActivityCard />;
		}
	};

	return (
		<div>
			<PageHeader
				width="wide"
				title="Mesh"
				description="Connect this Kinora to other instances. Members share facts about torrents, such as hashes and titles, and never files or links."
				gradientFrom="purple-600/10"
				gradientVia="violet-600/10"
				gradientTo="blue-600/10"
			/>
			<div className="px-6 py-8">
				<div className="space-y-6">
					<div className="border-b border-border">
						<div
							role="tablist"
							aria-label="Mesh settings"
							className="flex flex-wrap gap-1"
						>
							{TABS.map((tab) => {
								const active = activeTab.id === tab.id;
								const Icon = tab.icon;
								return (
									<button
										key={tab.id}
										type="button"
										role="tab"
										aria-selected={active}
										onClick={() => selectTab(tab.id)}
										className={`relative flex flex-shrink-0 items-center gap-2 px-4 py-3 text-sm font-medium whitespace-nowrap border-b-2 transition cursor-pointer ${
											active
												? "border-primary text-foreground"
												: "border-transparent text-muted-foreground hover:text-foreground hover:border-border"
										}`}
									>
										<Icon className="w-4 h-4" />
										{tab.label}
									</button>
								);
							})}
						</div>
					</div>

					<p className="text-sm text-muted-foreground">
						{activeTab.intro}
					</p>

					{overview && (
						<MeshStateNotice
							overview={overview}
							onOpenTab={(id) => selectTab(id as MeshTabId)}
						/>
					)}

					{error && !overview ? (
						<div className="bg-destructive/10 border border-destructive/50 rounded-lg p-4 text-sm">
							{errorDetail(error) ||
								"Couldn't load the mesh settings"}
						</div>
					) : isLoading || !overview ? (
						<div className="text-center py-8 text-muted-foreground">
							Loading mesh settings...
						</div>
					) : (
						renderTab(overview)
					)}
				</div>
			</div>
		</div>
	);
}
