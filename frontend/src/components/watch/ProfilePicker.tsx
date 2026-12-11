"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import { Loader2, Lock, Settings2 } from "lucide-react";
import { describeProfileError, type ViewerProfile } from "@/lib/api/watch";
import ProfileAvatar from "./ProfileAvatar";
import { useSelectProfile, useViewerProfiles } from "./useViewerProfiles";

// The PIN pad opens only for a profile with a PIN, so its code loads then.
const PinPad = dynamic(() => import("./PinPad"), { ssr: false });

interface ProfilePickerProps {
	onChosen: (profile: ViewerProfile) => void;
	// Shows a Manage profiles button when set.
	onManage?: () => void;
}

// The "Who is watching" screen. Profiles with a PIN open the PIN pad first.
export default function ProfilePicker({
	onChosen,
	onManage,
}: ProfilePickerProps) {
	const { data: profiles, isPending, isError } = useViewerProfiles();
	const select = useSelectProfile();
	const [pinFor, setPinFor] = useState<ViewerProfile | null>(null);
	const [error, setError] = useState<string | null>(null);

	const choose = (profile: ViewerProfile, pin?: string) => {
		setError(null);
		select.mutate(
			{ id: profile.id, pin },
			{
				onSuccess: () => {
					setPinFor(null);
					onChosen(profile);
				},
				onError: (failure) => setError(describeProfileError(failure)),
			},
		);
	};

	const open = (profile: ViewerProfile) => {
		if (profile.hasPin) {
			setError(null);
			setPinFor(profile);
		} else {
			choose(profile);
		}
	};

	return (
		<div className="w-full flex flex-col items-center justify-center px-4 py-12 min-h-full">
			<h1
				className="font-bold text-center mb-10"
				style={{ fontSize: "clamp(1.75rem, 4vw, 3rem)" }}
			>
				Who is watching?
			</h1>
			{isPending ? (
				<Loader2 className="w-10 h-10 animate-spin text-muted-foreground" />
			) : isError ? (
				<p className="text-muted-foreground">
					Profiles could not be loaded.
				</p>
			) : (
				<ul
					className="flex flex-wrap justify-center gap-6"
					style={{ maxWidth: 960 }}
				>
					{(profiles ?? []).map((profile, index) => (
						<li key={profile.id}>
							<button
								type="button"
								onClick={() => open(profile)}
								disabled={select.isPending}
								data-spatial-default={index === 0 || undefined}
								className="watch-focus group flex flex-col items-center gap-3 p-3 rounded-2xl cursor-pointer disabled:opacity-60"
								aria-label={`${profile.name}${profile.hasPin ? ", PIN protected" : ""}${profile.isKids ? ", kids profile" : ""}`}
							>
								<span className="relative">
									<ProfileAvatar
										avatar={profile.avatar}
										color={profile.color}
										size={112}
									/>
									{profile.hasPin && (
										<span className="absolute -bottom-2 -right-2 p-1.5 rounded-full bg-card border border-border">
											<Lock className="w-4 h-4 text-muted-foreground" />
										</span>
									)}
								</span>
								<span className="text-lg font-medium text-foreground/70 group-hover:text-foreground transition">
									{profile.name}
								</span>
								{profile.isKids && (
									<span className="px-2 py-0.5 rounded-md text-xs font-medium bg-primary/20 text-primary">
										Kids
									</span>
								)}
							</button>
						</li>
					))}
				</ul>
			)}
			{error && !pinFor && (
				<p className="mt-6 text-sm text-destructive" role="alert">
					{error}
				</p>
			)}
			{onManage && (
				<button
					type="button"
					onClick={onManage}
					className="watch-focus mt-12 inline-flex items-center gap-2 px-5 py-3 rounded-lg border-2 border-border text-foreground/70 hover:text-foreground hover:bg-accent transition cursor-pointer font-medium"
				>
					<Settings2 className="w-5 h-5" />
					Manage profiles
				</button>
			)}
			{pinFor && (
				<PinPad
					title={`PIN for ${pinFor.name}`}
					subtitle="Enter the profile PIN."
					error={error}
					busy={select.isPending}
					onSubmit={(pin) => choose(pinFor, pin)}
					onCancel={() => {
						setPinFor(null);
						setError(null);
					}}
				/>
			)}
		</div>
	);
}
