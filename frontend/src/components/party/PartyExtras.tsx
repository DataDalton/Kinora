"use client";

import dynamic from "next/dynamic";
import { useEffect, useMemo, useRef, useState, type RefObject } from "react";
import { MessageCircle, Sparkles, Users } from "lucide-react";
import type { PlaybackMediaType } from "@/lib/api/playback";
import {
	setReactionReplay,
	storedReactions,
	type PartyQuality,
	type ReactionKind,
} from "@/lib/party/api";
import type { PartyRoom } from "@/lib/party/room";
import { FADE_CLASS, fadeStyle } from "@/components/player/usePresence";
import { PARTY_BUTTON_CLASS } from "./partyButtonClass";
import ReactionOverlay, { type ReactionOverlayHandle } from "./ReactionOverlay";

// The party layer and the start dialog show only in a party or after Watch party is
// pressed, so their code loads then.
const PartyLayer = dynamic(() => import("./PartyLayer"), { ssr: false });
const PartyStartDialog = dynamic(() => import("./PartyStartDialog"), {
	ssr: false,
});

// Reactions within this many seconds of playback show together. A larger jump is a seek,
// which skips the reactions in between.
const REPLAY_JUMP_SECONDS = 2;

export interface PartyExtrasProps {
	room: PartyRoom | null;
	videoRef: RefObject<HTMLVideoElement | null>;
	mediaType: PlaybackMediaType;
	mediaId: number;
	title: string;
	controlsShown: boolean;
	// Space the bottom controls take, so floating reactions stay above them.
	bottomOffset: number;
	// Opens the party a host just started. Without it the player offers no party start.
	onPartyStarted?: (partyId: number) => void;
	// The quality the player plays now, which a party started here keeps. Null is the file's own.
	partyQuality?: PartyQuality | null;
	// Receives the width the open party panel covers at the right, zero while it is closed.
	onPanelInset?: (px: number) => void;
}

// The watch party parts of the video player. In a party it keeps the video in step and shows
// the party panel and reactions. Otherwise it offers to start a party and replays reactions
// from earlier parties when the viewer turned that on.
export default function PartyExtras(props: PartyExtrasProps) {
	if (props.room) return <PartyLayer {...props} room={props.room} />;
	return <SoloExtras {...props} />;
}

function SoloExtras({
	videoRef,
	mediaType,
	mediaId,
	title,
	controlsShown,
	bottomOffset,
	onPartyStarted,
	partyQuality = null,
}: PartyExtrasProps) {
	const [starting, setStarting] = useState(false);
	const [reactions, setReactions] = useState<{
		key: string;
		list: Array<{ kind: ReactionKind; position: number }>;
		canHost: boolean;
	} | null>(null);
	// Whether the profile replays reactions from earlier parties. The server keeps it per
	// profile. replayChoice holds the latest change made here, which wins over the stored value.
	const [replayChoice, setReplayChoice] = useState<boolean | null>(null);
	const [serverReplay, setServerReplay] = useState(false);
	const replay = replayChoice ?? serverReplay;
	const itemKey = `${mediaType}:${mediaId}`;
	const list = useMemo(
		() => (reactions?.key === itemKey ? reactions.list : []),
		[reactions, itemKey],
	);
	const canHost =
		onPartyStarted !== undefined &&
		reactions?.key === itemKey &&
		reactions.canHost;
	const overlayRef = useRef<ReactionOverlayHandle>(null);

	useEffect(() => {
		let active = true;
		storedReactions(mediaType, mediaId).then(
			(found) => {
				if (!active) return;
				setReactions({
					key: itemKey,
					list: found.reactions,
					canHost: found.canHost,
				});
				setServerReplay(found.showReactions === true);
			},
			() => {},
		);
		return () => {
			active = false;
		};
	}, [mediaType, mediaId, itemKey]);

	// Shows each stored reaction as playback passes its position.
	useEffect(() => {
		const video = videoRef.current;
		if (!video || !replay || list.length === 0) return;
		let last = video.currentTime;
		const onTime = () => {
			const current = video.currentTime;
			const jump = current - last;
			if (jump > 0 && jump <= REPLAY_JUMP_SECONDS) {
				for (const reaction of list) {
					if (
						reaction.position > last &&
						reaction.position <= current
					)
						overlayRef.current?.show(reaction.kind);
				}
			}
			last = current;
		};
		video.addEventListener("timeupdate", onTime);
		return () => video.removeEventListener("timeupdate", onTime);
	}, [videoRef, replay, list]);

	const showReplayToggle = list.length > 0;
	if (!canHost && !showReplayToggle) return null;

	return (
		<>
			{replay && (
				<ReactionOverlay ref={overlayRef} bottom={bottomOffset} />
			)}
			<div
				className={`${FADE_CLASS} absolute right-4 flex items-center gap-2`}
				style={{ top: 72, ...fadeStyle(controlsShown, 0, -8) }}
			>
				{showReplayToggle && (
					<button
						onClick={() => {
							const next = !replay;
							setReplayChoice(next);
							setReactionReplay(next).then(
								(saved) => setReplayChoice(saved),
								() => setReplayChoice(!next),
							);
						}}
						className={PARTY_BUTTON_CLASS}
						aria-pressed={replay}
						title="Show reactions from parties"
					>
						<Sparkles
							className={`w-4 h-4 ${replay ? "text-primary" : ""}`}
						/>
						{replay ? "Party reactions on" : "Party reactions"}
					</button>
				)}
				{canHost && (
					<button
						onClick={() => {
							videoRef.current?.pause();
							setStarting(true);
						}}
						className={PARTY_BUTTON_CLASS}
					>
						<Users className="w-4 h-4" />
						Watch party
					</button>
				)}
			</div>
			{starting && (
				<PartyStartDialog
					mediaType={mediaType}
					mediaId={mediaId}
					title={title}
					getPosition={() => videoRef.current?.currentTime ?? 0}
					quality={partyQuality}
					onClose={() => setStarting(false)}
					onStarted={(snapshot) => {
						setStarting(false);
						onPartyStarted?.(snapshot.party.id);
					}}
				/>
			)}
		</>
	);
}
