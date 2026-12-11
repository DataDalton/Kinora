"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { Crown, KeyRound, Lock, Mail, Play, Users } from "lucide-react";
import { listParties, PARTIES_QUERY_KEY } from "@/lib/party/api";

const REFRESH_MS = 15000;

// Watch parties running on the server for titles this profile may watch. Shown in
// Settings for admins and on the Watch mode parties page for every viewer.
export default function WatchPartyList() {
	const { data, isLoading } = useQuery({
		queryKey: [PARTIES_QUERY_KEY],
		queryFn: listParties,
		refetchInterval: REFRESH_MS,
		staleTime: 0,
	});
	const parties = data?.parties ?? [];

	return (
		<div className="space-y-4">
			{data?.canHost && (
				<p className="text-sm text-muted-foreground">
					To start a party, play any title and choose Watch party in
					the player.
				</p>
			)}
			{isLoading && (
				<p className="text-sm text-muted-foreground">Loading</p>
			)}
			{!isLoading && parties.length === 0 && (
				<div className="bg-card border border-border rounded-xl p-6 text-center text-sm text-muted-foreground">
					No watch parties are running right now.
				</div>
			)}
			{parties.map((party) => (
				<div
					key={party.id}
					className="bg-card border border-border rounded-xl p-4 flex items-center gap-4"
				>
					<Users className="w-6 h-6 text-primary shrink-0" />
					<div className="flex-1 min-w-0 space-y-1">
						<p className="font-semibold truncate">{party.title}</p>
						<p className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
							<span className="flex items-center gap-1">
								<Crown className="w-3 h-3" />
								{party.isHost ? "You host" : party.hostName}
							</span>
							<span>
								{party.watching === 1
									? "1 watching"
									: `${party.watching} watching`}
							</span>
							{party.locked && (
								<span className="flex items-center gap-1">
									<Lock className="w-3 h-3" />
									Locked
								</span>
							)}
							{party.hasPin && (
								<span className="flex items-center gap-1">
									<KeyRound className="w-3 h-3" />
									PIN
								</span>
							)}
							{party.invited && !party.joined && (
								<span className="flex items-center gap-1 text-primary">
									<Mail className="w-3 h-3" />
									Invited
								</span>
							)}
						</p>
					</div>
					<Link
						href={`/play/${party.mediaType}/${party.mediaId}?party=${party.id}`}
						className="flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer"
					>
						<Play className="w-4 h-4" />
						{party.joined || party.isHost ? "Open" : "Join"}
					</Link>
				</div>
			))}
		</div>
	);
}
