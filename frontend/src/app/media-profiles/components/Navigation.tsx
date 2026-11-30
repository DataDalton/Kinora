"use client";

import {
	User,
	Search,
	FolderOutput,
	Languages,
	FileSearch,
	Award,
	FileText,
	Settings,
	Filter,
	Clock,
	Server,
	Files,
} from "lucide-react";
import { NavigationGroup } from "./types";
import { SCOPE_ICONS, scopeLabel, useMediaTypes } from "@/lib/mediaTypes";

interface NavigationTab {
	id: string;
	label: string;
}

// A section is either a library, named and drawn from the media type catalog, or a
// profile-wide section with its own label and icon.
type NavigationItem = {
	id: NavigationGroup;
	tabs: NavigationTab[];
} & (
	| { scope: string }
	| { label: string; icon: React.ComponentType<{ className?: string }> }
);

interface NavigationProps {
	activeGroup: NavigationGroup;
	activeTab: string;
	onGroupChange: (group: NavigationGroup) => void;
	onTabChange: (tab: string) => void;
}

const navigationStructure: NavigationItem[] = [
	{
		id: "profile",
		label: "Profile",
		icon: User,
		tabs: [
			{ id: "general", label: "General" },
			{ id: "languages", label: "Languages" },
			{ id: "validation", label: "Validation" },
			{ id: "seeding", label: "Seeding" },
		],
	},
	{
		id: "movies",
		scope: "movies",
		tabs: [
			{ id: "indexers", label: "Indexers" },
			{ id: "quality", label: "Quality" },
			{ id: "size", label: "Size" },
			{ id: "naming", label: "Naming" },
		],
	},
	{
		id: "tvshows",
		scope: "shows",
		tabs: [
			{ id: "indexers", label: "Indexers" },
			{ id: "quality", label: "Quality" },
			{ id: "size", label: "Size" },
			{ id: "naming", label: "Naming" },
			{ id: "options", label: "Options" },
		],
	},
	{
		id: "anime",
		scope: "anime",
		tabs: [
			{ id: "indexers", label: "Indexers" },
			{ id: "quality", label: "Quality" },
			{ id: "size", label: "Size" },
			{ id: "naming", label: "Naming" },
			{ id: "options", label: "Options" },
		],
	},
	{
		id: "music",
		scope: "music",
		tabs: [
			{ id: "indexers", label: "Indexers" },
			{ id: "quality", label: "Quality" },
			{ id: "naming", label: "Naming" },
		],
	},
	{
		id: "search",
		label: "Search & Trust",
		icon: Search,
		tabs: [
			{ id: "sorting", label: "Sorting" },
			{ id: "trust", label: "Trust" },
			{ id: "timing", label: "Timing" },
		],
	},
	{
		id: "fileoutput",
		label: "File Output",
		icon: FolderOutput,
		tabs: [{ id: "files", label: "Files" }],
	},
];

export default function Navigation({
	activeGroup,
	activeTab,
	onGroupChange,
	onTabChange,
}: NavigationProps) {
	const { data: mediaCatalog } = useMediaTypes();
	const labelOf = (item: NavigationItem) =>
		"scope" in item ? scopeLabel(mediaCatalog, item.scope) : item.label;
	const iconOf = (item: NavigationItem) =>
		"scope" in item ? SCOPE_ICONS[item.scope] : item.icon;
	const activeNavItem = navigationStructure.find(
		(item) => item.id === activeGroup,
	);

	return (
		<div className="flex h-full">
			{/* Sidebar with main groups */}
			<div className="w-56 bg-muted/30 border-r border-border overflow-y-auto">
				<div className="p-2 space-y-1">
					{navigationStructure.map((item) => {
						const Icon = iconOf(item);
						const isActive = activeGroup === item.id;

						return (
							<button
								key={item.id}
								type="button"
								onClick={() => {
									onGroupChange(item.id);
									if (item.tabs.length > 0) {
										onTabChange(item.tabs[0].id);
									}
								}}
								className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-lg transition-all cursor-pointer ${
									isActive
										? "bg-primary text-primary-foreground font-medium shadow-sm"
										: "text-foreground hover:bg-muted/50"
								}`}
							>
								<Icon className="w-5 h-5 flex-shrink-0" />
								<span className="text-sm truncate">
									{labelOf(item)}
								</span>
							</button>
						);
					})}
				</div>
			</div>

			{/* Tabs for the selected group */}
			{activeNavItem && activeNavItem.tabs.length > 0 && (
				<div className="w-48 bg-muted/10 border-r border-border overflow-y-auto">
					<div className="p-2 space-y-1">
						<h3 className="text-xs font-semibold text-muted-foreground uppercase tracking-wider px-3 py-2">
							{labelOf(activeNavItem)}
						</h3>
						{activeNavItem.tabs.map((tab) => {
							const isActive = activeTab === tab.id;

							return (
								<button
									key={tab.id}
									type="button"
									onClick={() => onTabChange(tab.id)}
									className={`w-full text-left px-3 py-2 rounded-lg transition-colors text-sm cursor-pointer ${
										isActive
											? "bg-primary/10 text-primary font-medium border-l-2 border-primary"
											: "text-foreground hover:bg-muted/50"
									}`}
								>
									{tab.label}
								</button>
							);
						})}
					</div>
				</div>
			)}
		</div>
	);
}

export type { NavigationProps };
