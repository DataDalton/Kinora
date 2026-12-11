"use client";

import { useEffect, useRef, useState } from "react";
import { MessageCircle, Users } from "lucide-react";
import type { PartyRoom } from "@/lib/party/room";
import { FADE_CLASS, fadeStyle } from "@/components/player/usePresence";
import PartyClosingBanner from "./PartyClosingBanner";
import type { PartyExtrasProps } from "./PartyExtras";
import PartyPanel, { usePartyView, type PartyPanelTab } from "./PartyPanel";
import { PARTY_BUTTON_CLASS } from "./partyButtonClass";
import ReactionOverlay, { type ReactionOverlayHandle } from "./ReactionOverlay";

// The party parts of the video player while in a party. It keeps the video in step and
// shows the party panel, reactions and the countdown to the party's end.
export default function PartyLayer({
	room,
	videoRef,
	controlsShown,
	bottomOffset,
	onPanelInset,
}: PartyExtrasProps & { room: PartyRoom }) {
	const view = usePartyView(room);
	const [panelOpen, setPanelOpen] = useState(false);
	const [panelTab, setPanelTab] = useState<PartyPanelTab>("chat");
	const overlayRef = useRef<ReactionOverlayHandle>(null);
	const [lastChatSeen, setLastChatSeen] = useState(view.chat.length);
	const unread = panelOpen ? 0 : Math.max(0, view.chat.length - lastChatSeen);

	useEffect(() => {
		const video = videoRef.current;
		if (!video) return;
		return room.attach(video);
	}, [room, videoRef]);

	useEffect(
		() =>
			room.onReaction((reaction) =>
				overlayRef.current?.show(reaction.kind, reaction.by),
			),
		[room],
	);

	const watching = view.members.filter((member) => member.watching).length;
	const openPanel = (tab: PartyPanelTab) => {
		setPanelTab(tab);
		setPanelOpen(true);
		setLastChatSeen(view.chat.length);
	};

	return (
		<>
			<ReactionOverlay ref={overlayRef} bottom={bottomOffset} />
			<div
				className={`${FADE_CLASS} absolute right-4 flex items-center gap-2`}
				style={{
					top: 72,
					...fadeStyle(controlsShown && !panelOpen, 0, -8),
				}}
			>
				<button
					onClick={() => openPanel("chat")}
					className={PARTY_BUTTON_CLASS}
					aria-label="Open the party panel"
				>
					<Users className="w-4 h-4" />
					{watching}
					{unread > 0 && (
						<span className="flex items-center gap-1 text-primary">
							<MessageCircle className="w-4 h-4" />
							{unread}
						</span>
					)}
				</button>
			</div>
			{!panelOpen && view.notice && (
				<div
					className="absolute left-0 right-0 flex justify-center pointer-events-none"
					style={{ top: 96 }}
					role="status"
				>
					<span className="px-3 py-1.5 rounded-lg bg-black/60 text-white text-sm font-medium">
						{view.notice}
					</span>
				</div>
			)}
			{!panelOpen && view.closing && !view.ended && (
				<div
					className="absolute left-0 right-0 flex justify-center px-4"
					style={{ top: 136 }}
				>
					<PartyClosingBanner
						room={room}
						tone="overlay"
						onAddSomething={() => openPanel("queue")}
					/>
				</div>
			)}
			{panelOpen && (
				<PartyPanel
					room={room}
					initialTab={panelTab}
					onInsetChange={onPanelInset}
					onClose={() => {
						setPanelOpen(false);
						setLastChatSeen(view.chat.length);
					}}
				/>
			)}
			{view.ended && !panelOpen && (
				<div
					className="absolute left-0 right-0 flex justify-center"
					style={{ top: 120 }}
					role="status"
				>
					<span className="px-3 py-1.5 rounded-lg bg-black/60 text-white text-sm font-medium">
						{view.ended} You can keep watching on your own.
					</span>
				</div>
			)}
		</>
	);
}
