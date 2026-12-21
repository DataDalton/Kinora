"use client";

import {
	useEffect,
	useRef,
	useState,
	useSyncExternalStore,
	type FormEvent,
	type ReactNode,
} from "react";
import {
	Copy,
	Crown,
	DoorOpen,
	KeyRound,
	Link2,
	ListChecks,
	ListMusic,
	Lock,
	MessageCircle,
	QrCode,
	RefreshCw,
	Send,
	Settings,
	UserMinus,
	UserPlus,
	Users,
	X,
} from "lucide-react";
import SelectDropdown from "@/components/SelectDropdown";
import ConfirmModal from "@/components/ConfirmModal";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { apiErrorMessage } from "@/lib/apiError";
import {
	endParty,
	getInviteLink,
	inviteUsers,
	listInvitable,
	listJoins,
	removePartyMember,
	replaceInviteLink,
	updateParty,
	type InvitableUser,
	type InviteLink,
	type PartyJoinEntry,
	type PartyRules,
	type PartyUpdate,
	type PartyView,
} from "@/lib/party/api";
import type { PartyRoom } from "@/lib/party/room";
import {
	formatTimeOfDay,
	GUEST_COUNT_OPTIONS,
	guestCountLabel,
	guestLimitFromChoice,
	NO_GUEST_LIMIT,
	isValidPin,
	PARTY_FIELD_CLASS,
	PARTY_INPUT_CLASS,
	PartySection,
	PartySwitch,
	PinInput,
	useCopied,
	WhenILeaveDropdown,
} from "./PartyControls";
import PartyClosingBanner from "./PartyClosingBanner";
import { REACTIONS } from "./reactions";
import PartyMusicQueue from "./PartyMusicQueue";
import PartyVideoQueue from "./PartyVideoQueue";
import { withCleanup } from "@/lib/withCleanup";

export type PartyPanelTab = "chat" | "people" | "party" | "queue";

function failure(cause: unknown): string {
	return apiErrorMessage(cause, "That did not work. Try again.");
}

export function usePartyView(room: PartyRoom) {
	return useSyncExternalStore(room.subscribe, room.getView, room.getView);
}

// Wide enough for the host's four tabs on one row.
const PANEL_WIDTH = "23rem";
// Narrowest player width, in pixels, worth keeping the controls beside the open panel.
const MIN_PLAYER_BESIDE_PANEL = 480;

const TAB_CLASS =
	"flex-1 flex items-center justify-center gap-1.5 px-2 py-2 rounded-lg text-sm font-medium transition cursor-pointer";

const JOIN_OUTCOMES: Record<string, string> = {
	joined: "Joined",
	rejoined: "Joined again",
	bad_pin: "Wrong PIN",
	locked: "Party locked",
	full: "No room",
	ended: "Party over",
	no_guests: "Guests off",
	rate_limited: "Too many tries",
	not_allowed: "Removed earlier",
};

// The side panel of a watch party with chat, the people in it, the queue and, for the host,
// the party's settings. Guests see chat and people, and the song queue of a music party.
export default function PartyPanel({
	room,
	onClose,
	guestToken,
	onInsetChange,
	initialTab = "chat",
}: {
	room: PartyRoom;
	onClose: () => void;
	// The tab the panel opens on.
	initialTab?: PartyPanelTab;
	// Receives the width the panel covers at the right of the player, or zero when the panel
	// covers most of a narrow screen or closes, so the player's controls can stay beside it.
	onInsetChange?: (px: number) => void;
	// The party token of a guest, for the song queue of a music party.
	guestToken?: string | null;
}) {
	const view = usePartyView(room);
	const [tab, setTab] = useState<PartyPanelTab>(initialTab);
	useModalDismiss({ onClose });
	const isHost = view.me.isHost;
	const watching = view.members.filter((member) => member.watching).length;
	const asideRef = useRef<HTMLElement>(null);

	useEffect(() => {
		const aside = asideRef.current;
		const parent = aside?.parentElement;
		if (!aside || !parent || !onInsetChange) return;
		const report = () => {
			const width = aside.offsetWidth;
			onInsetChange(
				parent.clientWidth - width >= MIN_PLAYER_BESIDE_PANEL
					? width
					: 0,
			);
		};
		report();
		const observer =
			typeof ResizeObserver === "undefined"
				? null
				: new ResizeObserver(report);
		observer?.observe(parent);
		return () => {
			observer?.disconnect();
			onInsetChange(0);
		};
	}, [onInsetChange]);

	return (
		<aside
			ref={asideRef}
			aria-label="Watch party"
			className="absolute top-0 right-0 bottom-0 max-w-[85vw] bg-card text-card-foreground border-border shadow-2xl flex flex-col"
			style={{
				borderLeftWidth: 1,
				borderLeftStyle: "solid",
				width: PANEL_WIDTH,
			}}
		>
			<div className="flex items-center gap-2 px-4 pt-4 pb-2">
				<Users className="w-5 h-5 text-primary" />
				<div className="flex-1 min-w-0">
					<p className="text-sm font-semibold truncate">
						Watch party
					</p>
					<p className="text-xs text-muted-foreground truncate">
						{watching === 1 ? "1 watching" : `${watching} watching`}
					</p>
				</div>
				<button
					onClick={onClose}
					className="p-2 rounded-full hover:bg-muted transition cursor-pointer"
					aria-label="Close the party panel"
					title="Close"
				>
					<X className="w-4 h-4" />
				</button>
			</div>
			<div className="flex flex-wrap gap-1 px-4 pb-2" role="tablist">
				<TabButton
					active={tab === "chat"}
					onClick={() => setTab("chat")}
					label="Chat"
					icon={<MessageCircle className="w-4 h-4" />}
				/>
				<TabButton
					active={tab === "people"}
					onClick={() => setTab("people")}
					label="People"
					icon={<Users className="w-4 h-4" />}
				/>
				{(view.party.mediaType === "track" ||
					view.me.kind !== "guest") && (
					<TabButton
						active={tab === "queue"}
						onClick={() => setTab("queue")}
						label="Queue"
						icon={<ListMusic className="w-4 h-4" />}
					/>
				)}
				{isHost && (
					<TabButton
						active={tab === "party"}
						onClick={() => setTab("party")}
						label="Party"
						icon={<Settings className="w-4 h-4" />}
					/>
				)}
			</div>
			{view.ended && (
				<p className="mx-4 mb-2 px-3 py-2 rounded-lg bg-muted text-sm">
					{view.ended}
				</p>
			)}
			<PartyClosingBanner
				room={room}
				tone="panel"
				onAddSomething={() => setTab("queue")}
			/>
			<div className="flex-1 flex flex-col" style={{ minHeight: 0 }}>
				{tab === "chat" && <ChatTab room={room} />}
				{tab === "people" && <PeopleTab room={room} />}
				{tab === "party" && isHost && <HostTab room={room} />}
				{tab === "queue" &&
					(view.party.mediaType === "track" ? (
						<PartyMusicQueue room={room} guestToken={guestToken} />
					) : (
						view.me.kind !== "guest" && (
							<PartyVideoQueue room={room} />
						)
					))}
			</div>
		</aside>
	);
}

function TabButton({
	active,
	onClick,
	label,
	icon,
}: {
	active: boolean;
	onClick: () => void;
	label: string;
	icon: ReactNode;
}) {
	return (
		<button
			role="tab"
			aria-selected={active}
			onClick={onClick}
			className={`${TAB_CLASS} ${active ? "bg-primary text-primary-foreground" : "bg-muted hover:bg-muted/80"}`}
		>
			{icon}
			{label}
		</button>
	);
}

function ChatTab({ room }: { room: PartyRoom }) {
	const view = usePartyView(room);
	const [text, setText] = useState("");
	const listRef = useRef<HTMLDivElement>(null);
	const count = view.chat.length;

	useEffect(() => {
		const list = listRef.current;
		if (list) list.scrollTop = list.scrollHeight;
	}, [count]);

	const submit = (event: FormEvent) => {
		event.preventDefault();
		if (room.sendChat(text)) setText("");
	};

	return (
		<>
			<div
				ref={listRef}
				className="flex-1 overflow-y-auto px-4 space-y-3"
				style={{ minHeight: 0 }}
				aria-live="polite"
			>
				{view.chat.length === 0 && (
					<p className="text-sm text-muted-foreground">
						Messages and reactions show here for everyone in the
						party.
					</p>
				)}
				{view.chat.map((message) => (
					<div key={message.id} className="text-sm">
						<p className="text-xs text-muted-foreground">
							{message.author ?? "Someone"}
							{message.authorKind === "host" && " (host)"}
							{message.authorKind === "guest" && " (guest)"}
						</p>
						<p
							className="break-words"
							style={{ whiteSpace: "pre-wrap" }}
						>
							{message.text}
						</p>
					</div>
				))}
			</div>
			<div className="p-4 space-y-3 border-t border-border">
				<div
					className="flex items-center justify-between gap-1"
					aria-label="Reactions"
				>
					{REACTIONS.map(({ kind, label, Icon, color }) => (
						<button
							key={kind}
							type="button"
							onClick={() => room.sendReaction(kind)}
							disabled={view.ended !== null}
							className="p-2 rounded-full hover:bg-muted transition cursor-pointer disabled:opacity-50"
							aria-label={label}
							title={label}
						>
							<Icon className="w-5 h-5" style={{ color }} />
						</button>
					))}
				</div>
				<form onSubmit={submit} className="flex items-center gap-2">
					<input
						value={text}
						onChange={(event) =>
							setText(event.target.value.slice(0, 500))
						}
						placeholder="Say something"
						aria-label="Chat message"
						disabled={view.ended !== null}
						className={PARTY_INPUT_CLASS}
					/>
					<button
						type="submit"
						disabled={!text.trim() || view.ended !== null}
						className="p-2 rounded-lg bg-primary text-primary-foreground hover:opacity-90 transition cursor-pointer disabled:opacity-50"
						aria-label="Send"
						title="Send"
					>
						<Send className="w-4 h-4" />
					</button>
				</form>
				{view.notice && (
					<p className="text-xs text-muted-foreground" role="status">
						{view.notice}
					</p>
				)}
			</div>
		</>
	);
}

function PeopleTab({ room }: { room: PartyRoom }) {
	const view = usePartyView(room);
	const isHost = view.me.isHost;
	const [error, setError] = useState<string | null>(null);
	const [removing, setRemoving] = useState<{
		id: number;
		name: string;
	} | null>(null);
	const [inviting, setInviting] = useState(false);

	const remove = async (memberId: number) => {
		setError(null);
		try {
			await removePartyMember(room.partyId, memberId);
		} catch (cause) {
			setError(failure(cause));
		}
	};

	return (
		<div
			className="flex-1 overflow-y-auto px-4 pb-4 space-y-3"
			style={{ minHeight: 0 }}
		>
			<ul className="space-y-2">
				{view.members.map((member) => (
					<li
						key={member.id}
						className="flex items-center gap-2 text-sm"
					>
						<span
							className="inline-block w-2 h-2 rounded-full shrink-0"
							style={{
								backgroundColor: member.watching
									? "#22c55e"
									: "#6b7280",
							}}
							title={
								member.watching ? "Watching" : "Not watching"
							}
						/>
						<span className="flex-1 min-w-0 truncate">
							{member.name}
							{member.id === view.me.memberId && " (you)"}
						</span>
						{member.kind === "host" && (
							<Crown
								className="w-4 h-4 text-primary"
								aria-label="Host"
							/>
						)}
						{member.kind === "guest" && (
							<span className="text-xs text-muted-foreground">
								Guest
							</span>
						)}
						{member.kind === "member" && !member.joined && (
							<span className="text-xs text-muted-foreground">
								Invited
							</span>
						)}
						{isHost && member.kind !== "host" && (
							<button
								onClick={() =>
									setRemoving({
										id: member.id,
										name: member.name,
									})
								}
								className="p-1.5 rounded-full hover:bg-muted transition cursor-pointer"
								aria-label={`Remove ${member.name}`}
								title="Remove"
							>
								<UserMinus className="w-4 h-4" />
							</button>
						)}
					</li>
				))}
			</ul>
			{error && <p className="text-xs text-destructive">{error}</p>}
			{isHost && (
				<button
					onClick={() => setInviting(true)}
					className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-muted hover:bg-muted/80 transition text-sm font-medium cursor-pointer"
				>
					<UserPlus className="w-4 h-4" />
					Invite people with accounts
				</button>
			)}
			{inviting && (
				<InviteMembersDialog
					partyId={room.partyId}
					onClose={() => setInviting(false)}
				/>
			)}
			<ConfirmModal
				isOpen={removing !== null}
				title="Remove from the party"
				message={
					removing
						? `${removing.name} leaves the party at once and cannot come back with the same link.`
						: ""
				}
				confirmText="Remove"
				variant="danger"
				onCancel={() => setRemoving(null)}
				onConfirm={() => {
					if (removing) void remove(removing.id);
					setRemoving(null);
				}}
			/>
		</div>
	);
}

function InviteMembersDialog({
	partyId,
	onClose,
}: {
	partyId: number;
	onClose: () => void;
}) {
	const backdrop = useModalDismiss({ onClose, closeOnOutsideClick: true });
	const [users, setUsers] = useState<InvitableUser[] | null>(null);
	const [error, setError] = useState<string | null>(null);

	useEffect(() => {
		let active = true;
		listInvitable(partyId).then(
			(found) => active && setUsers(found),
			(cause) => active && setError(failure(cause)),
		);
		return () => {
			active = false;
		};
	}, [partyId]);

	const invite = async (userId: number) => {
		setError(null);
		try {
			await inviteUsers(partyId, [userId]);
			setUsers((current) =>
				(current ?? []).map((user) =>
					user.id === userId ? { ...user, invited: true } : user,
				),
			);
		} catch (cause) {
			setError(failure(cause));
		}
	};

	return (
		<div
			className="fixed inset-0 backdrop-blur-sm bg-background/50 z-[60] flex items-center justify-center p-4"
			{...backdrop}
		>
			<div
				role="dialog"
				aria-modal="true"
				aria-label="Invite people"
				className="bg-background rounded-lg max-w-md w-full border border-border shadow-2xl p-6 space-y-4 max-h-[90vh] overflow-y-auto"
			>
				<div className="flex items-center justify-between">
					<h2 className="text-lg font-semibold">Invite people</h2>
					<button
						onClick={onClose}
						className="p-2 rounded-full hover:bg-muted transition cursor-pointer"
						aria-label="Close"
					>
						<X className="w-4 h-4" />
					</button>
				</div>
				<p className="text-sm text-muted-foreground">
					Invited people get a notice and can join even while the
					party is locked or has a PIN.
				</p>
				{error && <p className="text-sm text-destructive">{error}</p>}
				<ul
					className="space-y-2 overflow-y-auto"
					style={{ maxHeight: 320 }}
				>
					{users === null && !error && (
						<li className="text-sm text-muted-foreground">
							Loading
						</li>
					)}
					{users?.length === 0 && (
						<li className="text-sm text-muted-foreground">
							There is nobody else to invite.
						</li>
					)}
					{users?.map((user) => (
						<li
							key={user.id}
							className="flex items-center gap-2 text-sm"
						>
							<span className="flex-1 truncate">
								{user.username}
							</span>
							{user.joined ? (
								<span className="text-xs text-muted-foreground">
									In the party
								</span>
							) : user.invited ? (
								<span className="text-xs text-muted-foreground">
									Invited
								</span>
							) : (
								<button
									onClick={() => void invite(user.id)}
									className="px-3 py-1.5 rounded-lg bg-primary text-primary-foreground hover:opacity-90 transition text-xs font-medium cursor-pointer"
								>
									Invite
								</button>
							)}
						</li>
					))}
				</ul>
			</div>
		</div>
	);
}

function HostTab({ room }: { room: PartyRoom }) {
	const view = usePartyView(room);
	const party = view.party as PartyView;
	const rules: PartyRules | undefined = party.rules;
	const [error, setError] = useState<string | null>(null);
	const [saving, setSaving] = useState(false);
	const [link, setLink] = useState<InviteLink | null>(null);
	const [showQr, setShowQr] = useState(false);
	const [pin, setPin] = useState("");
	const [joins, setJoins] = useState<PartyJoinEntry[] | null>(null);
	const [confirmEnd, setConfirmEnd] = useState(false);
	const [copied, copy] = useCopied();

	useEffect(() => {
		let active = true;
		getInviteLink(room.partyId).then(
			(found) => active && setLink(found),
			() => {},
		);
		return () => {
			active = false;
		};
	}, [room.partyId]);

	const save = async (update: PartyUpdate) => {
		setError(null);
		setSaving(true);
		await withCleanup(
			async () => {
				try {
					await updateParty(room.partyId, update);
				} catch (cause) {
					setError(failure(cause));
				}
			},
			() => {
				setSaving(false);
			},
		);
	};

	const rotate = async () => {
		setError(null);
		try {
			setLink(await replaceInviteLink(room.partyId));
		} catch (cause) {
			setError(failure(cause));
		}
	};

	const loadJoins = async () => {
		try {
			setJoins(await listJoins(room.partyId));
		} catch (cause) {
			setError(failure(cause));
		}
	};

	if (!rules) return null;
	const guestChoice = rules.maxGuests ?? NO_GUEST_LIMIT;

	return (
		<div
			className="flex-1 overflow-y-auto px-4 pb-4 space-y-5"
			style={{ minHeight: 0 }}
		>
			<PartySection
				title="Guest link"
				icon={<Link2 className="w-3 h-3" />}
			>
				<div className="flex items-center gap-2">
					<input
						readOnly
						value={link?.inviteUrl ?? ""}
						aria-label="Guest link"
						className={PARTY_INPUT_CLASS}
						onFocus={(event) => event.currentTarget.select()}
					/>
					<button
						onClick={() => link && copy(link.inviteUrl)}
						className="p-2 rounded-lg bg-muted hover:bg-muted/80 transition cursor-pointer"
						aria-label="Copy the guest link"
						title={copied ? "Copied" : "Copy"}
					>
						<Copy className="w-4 h-4" />
					</button>
				</div>
				{copied && (
					<p className="text-xs text-muted-foreground">Copied</p>
				)}
				<div className="flex items-center gap-2">
					<button
						onClick={() => setShowQr(!showQr)}
						className="flex-1 flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-muted hover:bg-muted/80 transition text-sm cursor-pointer"
					>
						<QrCode className="w-4 h-4" />
						{showQr ? "Hide QR code" : "Show QR code"}
					</button>
					<button
						onClick={() => void rotate()}
						className="flex-1 flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-muted hover:bg-muted/80 transition text-sm cursor-pointer"
						title="Earlier links stop working. Guests already in stay."
					>
						<RefreshCw className="w-4 h-4" />
						New link
					</button>
				</div>
				{showQr && link?.qrCode && (
					<div className="flex justify-center">
						{/* eslint-disable-next-line @next/next/no-img-element --
						     The API returns this as a data URI, which next/image cannot optimize. */}
						<img
							src={link.qrCode}
							alt="QR code that opens the guest link"
							className="rounded-2xl"
							style={{
								width: 200,
								height: 200,
								imageRendering: "pixelated",
								background: "#ffffff",
							}}
						/>
					</div>
				)}
			</PartySection>

			<PartySection title="Guests" icon={<Users className="w-3 h-3" />}>
				<PartySwitch
					checked={rules.allowGuests}
					disabled={saving}
					onChange={(allowGuests) => void save({ allowGuests })}
					label="Guests without accounts"
					description="Turning this off sends every guest out at once."
				/>
				<PartySwitch
					checked={rules.guestControl}
					disabled={saving}
					onChange={(guestControl) => void save({ guestControl })}
					label="Guests may pause and seek"
				/>
				<SelectDropdown
					value={guestChoice}
					options={
						GUEST_COUNT_OPTIONS.some(
							(option) => option.value === guestChoice,
						)
							? GUEST_COUNT_OPTIONS
							: [
									...GUEST_COUNT_OPTIONS,
									{
										value: guestChoice,
										label: guestCountLabel(guestChoice),
									},
								]
					}
					onChange={(choice) =>
						void save({ maxGuests: guestLimitFromChoice(choice) })
					}
					ariaLabel="Most guests"
					className={PARTY_FIELD_CLASS}
					disabled={saving}
				/>
			</PartySection>

			<PartySection
				title="When I leave"
				icon={<DoorOpen className="w-3 h-3" />}
			>
				<WhenILeaveDropdown
					endWhenHostLeaves={rules.endWhenHostLeaves}
					onChange={(endWhenHostLeaves) =>
						void save({ endWhenHostLeaves })
					}
					disabled={saving}
				/>
			</PartySection>

			<PartySection title="Access" icon={<Lock className="w-3 h-3" />}>
				<PartySwitch
					checked={rules.locked}
					disabled={saving}
					onChange={(locked) => void save({ locked })}
					label="Lock the party"
					description="Nobody new can join. Invited people still can."
				/>
				<div className="flex items-center gap-2">
					<KeyRound className="w-4 h-4 text-muted-foreground shrink-0" />
					<PinInput
						value={pin}
						onChange={setPin}
						label="New PIN"
						placeholder={rules.hasPin ? "PIN set" : "No PIN"}
					/>
					<button
						onClick={() => {
							void save({ pin });
							setPin("");
						}}
						disabled={!isValidPin(pin) || saving}
						className="px-3 py-2 rounded-lg bg-primary text-primary-foreground hover:opacity-90 transition text-sm font-medium cursor-pointer disabled:opacity-50"
					>
						Set
					</button>
				</div>
				{rules.hasPin && (
					<button
						onClick={() => void save({ pin: null })}
						disabled={saving}
						className="text-xs text-muted-foreground hover:text-foreground transition cursor-pointer"
					>
						Remove the PIN
					</button>
				)}
			</PartySection>

			<PartySection
				title="Join log"
				icon={<ListChecks className="w-3 h-3" />}
			>
				{joins === null ? (
					<button
						onClick={() => void loadJoins()}
						className="w-full px-3 py-2 rounded-lg bg-muted hover:bg-muted/80 transition text-sm cursor-pointer"
					>
						Show join attempts
					</button>
				) : (
					<ul className="space-y-1 text-xs">
						{joins.length === 0 && (
							<li className="text-muted-foreground">
								No joins yet.
							</li>
						)}
						{joins.map((entry) => (
							<li
								key={entry.id}
								className="flex items-center gap-2"
							>
								<span className="text-muted-foreground shrink-0">
									{formatTimeOfDay(entry.at)}
								</span>
								<span className="flex-1 min-w-0 truncate">
									{entry.name ?? "Unknown"}
									{entry.kind === "guest" ? " (guest)" : ""}
								</span>
								<span>
									{JOIN_OUTCOMES[entry.outcome] ??
										entry.outcome}
								</span>
							</li>
						))}
					</ul>
				)}
			</PartySection>

			{error && <p className="text-sm text-destructive">{error}</p>}

			<button
				onClick={() => setConfirmEnd(true)}
				className="w-full px-3 py-2 rounded-lg bg-destructive text-destructive-foreground hover:opacity-90 transition text-sm font-medium cursor-pointer"
			>
				End the party
			</button>
			<ConfirmModal
				isOpen={confirmEnd}
				title="End the watch party"
				message="Everyone leaves the party and guest links stop working."
				confirmText="End party"
				variant="danger"
				onCancel={() => setConfirmEnd(false)}
				onConfirm={() => {
					setConfirmEnd(false);
					endParty(room.partyId).catch((cause) =>
						setError(failure(cause)),
					);
				}}
			/>
		</div>
	);
}
