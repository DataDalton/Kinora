"use client";

import { useState } from "react";
import { Loader2, Lock, Pencil, Plus } from "lucide-react";
import type { ViewerProfile } from "@/lib/api/watch";
import ProfileAvatar from "./ProfileAvatar";
import ProfileEditor from "./ProfileEditor";
import { useViewerProfiles } from "./useViewerProfiles";
import { cardGridStyle } from "@/lib/pageLayout";

export const MAX_PROFILES = 8;

type Editing =
	| { mode: "list" }
	| { mode: "create" }
	| { mode: "edit"; profile: ViewerProfile };

function profileSummary(profile: ViewerProfile): string {
	const parts: string[] = [];
	if (profile.isKids)
		parts.push(
			profile.maxAge !== null
				? `Kids, age ${profile.maxAge} and under`
				: "Kids",
		);
	if (profile.dailyMinutes)
		parts.push(`${profile.dailyMinutes} minutes a day`);
	if (profile.bedtimeStart) parts.push(`Bedtime ${profile.bedtimeStart}`);
	if (profile.startInWatchMode) parts.push("Starts in Watch mode");
	return parts.join(" · ");
}

export default function ProfileManager({ onDone }: { onDone: () => void }) {
	const { data: profiles, isPending, isError } = useViewerProfiles();
	const [editing, setEditing] = useState<Editing>({ mode: "list" });
	const list = profiles ?? [];

	if (editing.mode !== "list") {
		return (
			<ProfileEditor
				key={editing.mode === "edit" ? editing.profile.id : "new"}
				profile={editing.mode === "edit" ? editing.profile : null}
				canDelete={list.length > 1}
				onDone={() => setEditing({ mode: "list" })}
			/>
		);
	}

	return (
		<div className="space-y-6">
			<div className="flex flex-wrap items-center gap-3">
				<h1
					className="font-bold"
					style={{ fontSize: "clamp(1.75rem, 3vw, 2.5rem)" }}
				>
					Manage profiles
				</h1>
				<button
					type="button"
					onClick={onDone}
					className="watch-focus ml-auto px-5 py-2.5 rounded-lg bg-primary text-primary-foreground font-semibold hover:opacity-90 transition cursor-pointer"
				>
					Done
				</button>
			</div>
			{isPending ? (
				<Loader2 className="w-10 h-10 animate-spin text-muted-foreground" />
			) : isError ? (
				<p className="text-muted-foreground">
					Profiles could not be loaded.
				</p>
			) : (
				<ul className="grid gap-3" style={cardGridStyle}>
					{list.map((profile, index) => {
						const summary = profileSummary(profile);
						return (
							<li key={profile.id}>
								<button
									type="button"
									onClick={() =>
										setEditing({ mode: "edit", profile })
									}
									data-spatial-default={
										index === 0 || undefined
									}
									className="watch-focus w-full flex items-center gap-4 p-4 rounded-xl bg-card border border-border hover:bg-accent transition text-left cursor-pointer"
									aria-label={`Edit ${profile.name}`}
								>
									<ProfileAvatar
										avatar={profile.avatar}
										color={profile.color}
										size={56}
									/>
									<span className="flex-1 min-w-0">
										<span className="flex items-center gap-2 text-lg font-semibold">
											<span className="truncate">
												{profile.name}
											</span>
											{profile.hasPin && (
												<Lock className="w-4 h-4 text-muted-foreground flex-shrink-0" />
											)}
										</span>
										{summary && (
											<span className="block text-sm text-muted-foreground truncate">
												{summary}
											</span>
										)}
									</span>
									<Pencil className="w-5 h-5 text-muted-foreground flex-shrink-0" />
								</button>
							</li>
						);
					})}
				</ul>
			)}
			{!isPending &&
				!isError &&
				(list.length < MAX_PROFILES ? (
					<button
						type="button"
						onClick={() => setEditing({ mode: "create" })}
						className="watch-focus inline-flex items-center gap-2 px-5 py-3 rounded-lg border-2 border-dashed border-border text-foreground/80 hover:bg-accent hover:text-foreground transition cursor-pointer font-medium"
					>
						<Plus className="w-5 h-5" />
						Add profile
					</button>
				) : (
					<p className="text-sm text-muted-foreground">
						An account holds up to {MAX_PROFILES} profiles.
					</p>
				))}
		</div>
	);
}
