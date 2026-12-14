"use client";

import {
	useEffect,
	useLayoutEffect,
	useRef,
	useState,
	type KeyboardEvent,
	type ReactNode,
	type RefObject,
} from "react";
import {
	Activity,
	Bookmark,
	BookmarkPlus,
	Camera,
	Cast,
	Check,
	ChevronLeft,
	ChevronRight,
	Gauge,
	Headphones,
	Info,
	Keyboard,
	Link2,
	ListOrdered,
	Loader2,
	Maximize,
	Minimize,
	PictureInPicture2,
	Repeat,
	Scissors,
	SlidersHorizontal,
	SunMedium,
	Timer,
	X,
	type LucideIcon,
} from "lucide-react";
import { hasNamedChapters } from "@/lib/playback/chapters";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import type { PlaybackChapter } from "@/lib/api/playback";
import { PLAYBACK_SPEEDS } from "@/lib/playback/labels";
import { ITEM_CLASS } from "./menuParts";
import {
	AudioPage,
	audioSummary,
	ChaptersPage,
	EqualizerPage,
	PicturePage,
	pictureSummary,
} from "./PlayerSettingsPages";
import type { PlayerSettingsControl } from "./usePlayerSettings";

const MENU_ITEM_SELECTOR = '[role^="menuitem"]:not([disabled])';

// The rate as the speed button and menus write it, such as "1x" or "1.25x".
export function rateLabel(rate: number): string {
	return `${rate}x`;
}

// Up, down, Home and End move between a menu's items, for keyboards and TV remotes.
function moveMenuFocus(event: KeyboardEvent<HTMLElement>) {
	const keys = ["ArrowDown", "ArrowUp", "Home", "End"];
	if (!keys.includes(event.key)) return;
	const items = [
		...event.currentTarget.querySelectorAll<HTMLElement>(
			MENU_ITEM_SELECTOR,
		),
	];
	if (items.length === 0) return;
	event.preventDefault();
	event.stopPropagation();
	const position = items.indexOf(document.activeElement as HTMLElement);
	const next =
		event.key === "Home"
			? 0
			: event.key === "End"
				? items.length - 1
				: (position +
						(event.key === "ArrowDown" ? 1 : -1) +
						items.length) %
					items.length;
	items[next]?.focus();
}

// Focuses the checked item of a menu, or its first item, once it opens.
function useFirstFocus(ref: RefObject<HTMLElement | null>, key: unknown): void {
	useEffect(() => {
		const menu = ref.current;
		if (!menu) return;
		const target =
			menu.querySelector<HTMLElement>('[aria-checked="true"]') ??
			menu.querySelector<HTMLElement>(MENU_ITEM_SELECTOR);
		target?.focus();
	}, [ref, key]);
}

const MENU_CLASS =
	"bg-card text-card-foreground border border-border rounded-xl shadow-2xl p-1.5 overflow-y-auto";

function SpeedItems({
	rate,
	onRate,
}: {
	rate: number;
	onRate: (rate: number) => void;
}) {
	return (
		<>
			{PLAYBACK_SPEEDS.map((speed) => (
				<button
					key={speed}
					type="button"
					role="menuitemradio"
					aria-checked={speed === rate}
					onClick={() => onRate(speed)}
					className={ITEM_CLASS}
				>
					<span className="w-4 h-4 shrink-0">
						{speed === rate && (
							<Check className="w-4 h-4 text-primary" />
						)}
					</span>
					<span className="flex-1 font-mono">{rateLabel(speed)}</span>
					{speed === 1 && (
						<span className="text-xs text-muted-foreground">
							Normal
						</span>
					)}
				</button>
			))}
		</>
	);
}

// A small menu above a control bar button, closed by Escape or a click outside.
function AnchoredMenu({
	label,
	onClose,
	open,
	anchorRight,
	width,
	focusKey,
	onKeyDown,
	children,
}: {
	label: string;
	onClose: () => void;
	open: boolean;
	// Distance of the menu's right edge from the player's right edge, in pixels.
	anchorRight: number;
	width: number;
	// Changes when the menu shows another view, so focus moves into the new view.
	focusKey?: unknown;
	onKeyDown?: (event: KeyboardEvent<HTMLDivElement>) => boolean;
	children: ReactNode;
}) {
	const backdrop = useModalDismiss({
		onClose,
		closeOnOutsideClick: true,
		isOpen: open,
	});
	const menuRef = useRef<HTMLDivElement>(null);
	useFirstFocus(menuRef, focusKey);
	return (
		<div className="absolute inset-0" {...backdrop}>
			<div
				ref={menuRef}
				role="menu"
				aria-label={label}
				onKeyDown={(event) => {
					if (onKeyDown?.(event)) return;
					moveMenuFocus(event);
				}}
				className={`absolute ${MENU_CLASS}`}
				style={{
					// A page wider than the one the anchor was placed for moves left to stay
					// inside the player, with the same margin as at the right.
					right: `max(16px, min(${anchorRight}px, calc(100% - ${width}px - 16px)))`,
					bottom: "var(--player-menu-bottom, 96px)",
					width,
					maxWidth: "calc(100% - 32px)",
					maxHeight:
						"calc(100% - var(--player-menu-bottom, 96px) - 16px)",
				}}
			>
				{children}
			</div>
		</div>
	);
}

// The back row and rate list a menu shows in place of its items while picking a speed.
function SpeedView({
	rate,
	onRate,
	onBack,
}: {
	rate: number;
	onRate: (rate: number) => void;
	onBack: () => void;
}) {
	return (
		<>
			<button
				type="button"
				role="menuitem"
				onClick={onBack}
				className={`${ITEM_CLASS} font-medium`}
			>
				<ChevronLeft className="w-4 h-4 shrink-0" />
				<span className="flex-1">Speed</span>
			</button>
			<div className="my-1 border-t border-border" />
			<SpeedItems rate={rate} onRate={onRate} />
		</>
	);
}

// The item that opens the speed list, showing the current rate.
function SpeedEntry({ rate, onOpen }: { rate: number; onOpen: () => void }) {
	return (
		<button
			type="button"
			role="menuitem"
			aria-haspopup="menu"
			onClick={onOpen}
			onKeyDown={(event) => {
				if (event.key === "ArrowRight") {
					event.preventDefault();
					onOpen();
				}
			}}
			className={ITEM_CLASS}
		>
			<Gauge className="w-4 h-4 shrink-0 text-muted-foreground" />
			<span className="flex-1">Speed</span>
			<span
				className={`text-xs font-mono ${rate === 1 ? "text-muted-foreground" : "text-primary"}`}
			>
				{rateLabel(rate)}
			</span>
			<ChevronRight className="w-4 h-4 text-muted-foreground" />
		</button>
	);
}

// Left arrow leaves a page for the main items, the equalizer for the Audio page. Sliders and
// text fields keep the key for themselves.
function speedViewKeys<View extends string>(
	view: View | "main",
	setView: (view: View | "main") => void,
) {
	return (event: KeyboardEvent<HTMLDivElement>) => {
		if (view === "main" || event.key !== "ArrowLeft") return false;
		const target = event.target as HTMLElement | null;
		if (target?.tagName === "INPUT") return false;
		event.preventDefault();
		setView((view === "equalizer" ? "audio" : "main") as View | "main");
		return true;
	};
}

export interface MoreMenuActions {
	// Each action is null where it does not apply, such as listen mode for music.
	listening: boolean;
	onToggleListen: (() => void) | null;
	onBookmark: (() => void) | null;
	onClip: (() => void) | null;
	rate: number;
	onRate: (rate: number) => void;
	onStreamInfo: (() => void) | null;
	statsOpen: boolean;
	onToggleStats: (() => void) | null;
	// The Audio, Picture and Chapters pages and the screenshot action of
	// the video player. Left out where they do not apply.
	player?: MorePlayerActions | null;
}

export interface MorePlayerActions {
	settings: PlayerSettingsControl;
	// "show" for episodes, "movie" for movies, for "Remember for this show".
	titleWord: string;
	loudnessKnown: boolean;
	chapters: PlaybackChapter[];
	position: number;
	onSeek: (seconds: number) => void;
	// Null where screenshots are not offered.
	onScreenshot: (() => void) | null;
	screenshotBusy: boolean;
}

export type MoreView =
	| "main"
	| "speed"
	| "audio"
	| "equalizer"
	| "picture"
	| "chapters";

// Pages with sliders are wider, so a slider has room to move on a phone too.
const WIDE_VIEWS: MoreView[] = ["audio", "equalizer", "picture"];

// The item that opens a page, showing what is set on it.
function PageEntry({
	icon: Icon,
	label,
	detail,
	onOpen,
}: {
	icon: LucideIcon;
	label: string;
	detail: string | null;
	onOpen: () => void;
}) {
	return (
		<button
			type="button"
			role="menuitem"
			aria-haspopup="menu"
			onClick={onOpen}
			onKeyDown={(event) => {
				if (event.key === "ArrowRight") {
					event.preventDefault();
					onOpen();
				}
			}}
			className={ITEM_CLASS}
		>
			<Icon className="w-4 h-4 shrink-0 text-muted-foreground" />
			<span className="flex-1 min-w-0">
				<span className="block truncate">{label}</span>
				{detail && (
					<span className="block truncate text-xs text-primary">
						{detail}
					</span>
				)}
			</span>
			<ChevronRight className="w-4 h-4 text-muted-foreground" />
		</button>
	);
}

// The pages and rows the video player adds to the More menu.
function PlayerItems({
	player,
	setView,
	onClose,
}: {
	player: MorePlayerActions;
	setView: (view: MoreView) => void;
	onClose: () => void;
}) {
	const { settings } = player;
	return (
		<>
			<PageEntry
				icon={SlidersHorizontal}
				label="Audio"
				detail={audioSummary(
					settings.settings.audio,
					settings.eqPresets,
				)}
				onOpen={() => setView("audio")}
			/>
			<PageEntry
				icon={SunMedium}
				label="Picture"
				detail={pictureSummary(settings.settings.picture)}
				onOpen={() => setView("picture")}
			/>
			{hasNamedChapters(player.chapters) && (
				<PageEntry
					icon={ListOrdered}
					label="Chapters"
					detail={null}
					onOpen={() => setView("chapters")}
				/>
			)}
			{player.onScreenshot && (
				<button
					type="button"
					role="menuitem"
					onClick={() => {
						onClose();
						player.onScreenshot?.();
					}}
					disabled={player.screenshotBusy}
					className={ITEM_CLASS}
				>
					{player.screenshotBusy ? (
						<Loader2 className="w-4 h-4 shrink-0 animate-spin text-muted-foreground" />
					) : (
						<Camera className="w-4 h-4 shrink-0 text-muted-foreground" />
					)}
					<span className="flex-1">Take a screenshot</span>
					<span className="text-xs text-muted-foreground font-mono">
						s
					</span>
				</button>
			)}
		</>
	);
}

// The Audio, Equalizer, Picture or Chapters page of the More menu.
function PlayerPage({
	view,
	player,
	setView,
	onClose,
}: {
	view: MoreView;
	player: MorePlayerActions;
	setView: (view: MoreView) => void;
	onClose: () => void;
}) {
	const { settings } = player;
	const back = () => setView("main");
	const remember = settings.canRemember ? settings.setRemembered : null;
	if (view === "audio")
		return (
			<AudioPage
				audio={settings.settings.audio}
				onChange={settings.changeAudio}
				onReset={() => settings.reset("audio")}
				onBack={back}
				onEqualizer={() => setView("equalizer")}
				eqPresets={settings.eqPresets}
				loudnessKnown={player.loudnessKnown}
				error={settings.error}
				remembered={settings.remembered}
				onRemember={remember}
				titleWord={player.titleWord}
			/>
		);
	if (view === "equalizer")
		return (
			<EqualizerPage
				audio={settings.settings.audio}
				onChange={settings.changeAudio}
				onBack={() => setView("audio")}
				eqPresets={settings.eqPresets}
				onSavePresets={settings.saveEqPresets}
				error={settings.error}
			/>
		);
	if (view === "picture")
		return (
			<PicturePage
				picture={settings.settings.picture}
				onChange={settings.changePicture}
				onReset={() => settings.reset("picture")}
				onBack={back}
				error={settings.error}
				remembered={settings.remembered}
				onRemember={remember}
				titleWord={player.titleWord}
			/>
		);
	return (
		<ChaptersPage
			chapters={player.chapters}
			position={player.position}
			onSeek={(seconds) => {
				player.onSeek(seconds);
				onClose();
			}}
			onBack={back}
		/>
	);
}

// The control bar's More menu with the less used actions.
export function MoreMenu({
	actions,
	onClose,
	open = true,
	anchorRight,
	initialView = "main",
}: {
	actions: MoreMenuActions;
	onClose: () => void;
	open?: boolean;
	anchorRight: number;
	initialView?: MoreView;
}) {
	const [view, setView] = useState<MoreView>(initialView);
	// Closes first, so an action that opens another panel stays open.
	const run = (action: () => void) => () => {
		onClose();
		action();
	};
	const player = actions.player ?? null;
	return (
		<AnchoredMenu
			label="More"
			onClose={onClose}
			open={open}
			anchorRight={anchorRight}
			width={WIDE_VIEWS.includes(view) ? 320 : 264}
			focusKey={view}
			onKeyDown={speedViewKeys<MoreView>(view, setView)}
		>
			{view === "speed" ? (
				<SpeedView
					rate={actions.rate}
					onRate={(rate) => {
						actions.onRate(rate);
						onClose();
					}}
					onBack={() => setView("main")}
				/>
			) : view !== "main" && player ? (
				<PlayerPage
					view={view}
					player={player}
					setView={setView}
					onClose={onClose}
				/>
			) : (
				<>
					{actions.onToggleListen && (
						<MenuItem
							icon={Headphones}
							label="Listen mode"
							checked={actions.listening}
							onSelect={run(actions.onToggleListen)}
						/>
					)}
					{actions.onBookmark && (
						<MenuItem
							icon={BookmarkPlus}
							label="Bookmark this moment"
							onSelect={run(actions.onBookmark)}
						/>
					)}
					{actions.onClip && (
						<MenuItem
							icon={Scissors}
							label="Make a clip"
							onSelect={run(actions.onClip)}
						/>
					)}
					<SpeedEntry
						rate={actions.rate}
						onOpen={() => setView("speed")}
					/>
					{player && (
						<PlayerItems
							player={player}
							setView={setView}
							onClose={onClose}
						/>
					)}
					{(actions.onStreamInfo || actions.onToggleStats) && (
						<div className="my-1 border-t border-border" />
					)}
					{actions.onStreamInfo && (
						<MenuItem
							icon={Info}
							label="Stream info"
							onSelect={run(actions.onStreamInfo)}
						/>
					)}
					{actions.onToggleStats && (
						<MenuItem
							icon={Activity}
							label="Stats"
							hint="i"
							checked={actions.statsOpen}
							onSelect={run(actions.onToggleStats)}
						/>
					)}
				</>
			)}
		</AnchoredMenu>
	);
}

// The Watch elsewhere menu, which sends playback to another device or a floating window.
export function WatchElsewhereMenu({
	onPlayOn,
	casting,
	onPictureInPicture,
	inPictureInPicture,
	onClose,
	open = true,
	anchorRight,
}: {
	onPlayOn: () => void;
	// The device playing this item now, if any.
	casting: string | null;
	// Null where the browser has no picture in picture.
	onPictureInPicture: (() => void) | null;
	inPictureInPicture: boolean;
	onClose: () => void;
	open?: boolean;
	anchorRight: number;
}) {
	const run = (action: () => void) => () => {
		onClose();
		action();
	};
	return (
		<AnchoredMenu
			label="Watch elsewhere"
			onClose={onClose}
			open={open}
			anchorRight={anchorRight}
			width={280}
		>
			<MenuItem
				icon={Cast}
				label="Play on another device"
				detail={casting ? `Playing on ${casting}` : null}
				onSelect={run(onPlayOn)}
			/>
			{onPictureInPicture && (
				<MenuItem
					icon={PictureInPicture2}
					label={
						inPictureInPicture
							? "Leave picture in picture"
							: "Picture in picture"
					}
					onSelect={run(onPictureInPicture)}
				/>
			)}
		</AnchoredMenu>
	);
}

export interface ContextMenuActions {
	statsOpen: boolean;
	onToggleStats: () => void;
	loop: boolean;
	onToggleLoop: () => void;
	onCopyLink: () => Promise<boolean>;
	onCopyLinkAtTime: () => Promise<boolean>;
	// Null where the browser has no picture in picture.
	onPictureInPicture: (() => void) | null;
	rate: number;
	onRate: (rate: number) => void;
	onShortcuts: () => void;
	onStreamInfo: () => void;
	fullscreen: boolean;
	onToggleFullscreen: () => void;
	// Null where the item has no bookmarks, such as music.
	onBookmarks: (() => void) | null;
}

function MenuItem({
	icon: Icon,
	label,
	hint,
	checked,
	onSelect,
	trailing,
	detail,
}: {
	icon: LucideIcon;
	label: string;
	hint?: string;
	checked?: boolean;
	onSelect: () => void;
	trailing?: ReactNode;
	// A second line under the label.
	detail?: string | null;
}) {
	return (
		<button
			type="button"
			role={checked === undefined ? "menuitem" : "menuitemcheckbox"}
			aria-checked={checked}
			onClick={onSelect}
			className={ITEM_CLASS}
		>
			<Icon className="w-4 h-4 shrink-0 text-muted-foreground" />
			<span className="flex-1 min-w-0">
				<span className="block truncate">{label}</span>
				{detail && (
					<span className="block truncate text-xs text-muted-foreground">
						{detail}
					</span>
				)}
			</span>
			{hint && (
				<span className="text-xs text-muted-foreground font-mono">
					{hint}
				</span>
			)}
			{checked !== undefined && (
				<span
					className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
						checked ? "bg-primary" : "bg-muted"
					}`}
					aria-hidden="true"
				>
					<span
						className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
							checked ? "translate-x-6" : "translate-x-1"
						}`}
					/>
				</span>
			)}
			{trailing}
		</button>
	);
}

// The player's own right click menu, opened at the pointer or, from the keyboard, in the middle.
export function PlayerContextMenu({
	x,
	y,
	actions,
	onClose,
	open = true,
}: {
	x: number;
	y: number;
	actions: ContextMenuActions;
	onClose: () => void;
	open?: boolean;
}) {
	const backdrop = useModalDismiss({
		onClose,
		closeOnOutsideClick: true,
		isOpen: open,
	});
	const [view, setView] = useState<"main" | "speed">("main");
	const [copied, setCopied] = useState<"link" | "time" | null>(null);
	const menuRef = useRef<HTMLDivElement>(null);
	const [position, setPosition] = useState({ left: x, top: y });
	useFirstFocus(menuRef, view);

	// Keeps the menu inside the player, opening up or left of the pointer near an edge.
	useLayoutEffect(() => {
		const menu = menuRef.current;
		const parent = menu?.offsetParent as HTMLElement | null;
		if (!menu || !parent) return;
		const margin = 8;
		const width = menu.offsetWidth;
		const height = menu.offsetHeight;
		const left =
			x + width + margin > parent.clientWidth
				? Math.max(margin, x - width)
				: x;
		const top =
			y + height + margin > parent.clientHeight
				? Math.max(margin, parent.clientHeight - height - margin)
				: y;
		setPosition((current) =>
			current.left === left && current.top === top
				? current
				: { left, top },
		);
	}, [x, y, view]);

	// Closes first, so an action that opens another panel stays open.
	const run = (action: () => void) => () => {
		onClose();
		action();
	};
	const copy = (kind: "link" | "time", action: () => Promise<boolean>) => {
		void action().then((done) => {
			if (!done) return;
			setCopied(kind);
			window.setTimeout(onClose, 700);
		});
	};

	return (
		<div
			className="absolute inset-0"
			{...backdrop}
			onContextMenu={(event) => {
				event.preventDefault();
				onClose();
			}}
		>
			<div
				ref={menuRef}
				role="menu"
				aria-label="Player menu"
				onKeyDown={(event) => {
					if (speedViewKeys(view, setView)(event)) return;
					moveMenuFocus(event);
				}}
				onContextMenu={(event) => event.preventDefault()}
				className={`absolute ${MENU_CLASS}`}
				style={{
					left: position.left,
					top: position.top,
					width: 280,
					maxHeight: "calc(100% - 16px)",
				}}
			>
				{view === "speed" ? (
					<SpeedView
						rate={actions.rate}
						onRate={(rate) => {
							actions.onRate(rate);
							onClose();
						}}
						onBack={() => setView("main")}
					/>
				) : (
					<>
						<MenuItem
							icon={Activity}
							label="Stats"
							hint="i"
							checked={actions.statsOpen}
							onSelect={run(actions.onToggleStats)}
						/>
						<MenuItem
							icon={Repeat}
							label="Loop"
							checked={actions.loop}
							onSelect={run(actions.onToggleLoop)}
						/>
						<SpeedEntry
							rate={actions.rate}
							onOpen={() => setView("speed")}
						/>
						<div className="my-1 border-t border-border" />
						<MenuItem
							icon={copied === "link" ? Check : Link2}
							label={
								copied === "link" ? "Link copied" : "Copy link"
							}
							onSelect={() => copy("link", actions.onCopyLink)}
						/>
						<MenuItem
							icon={copied === "time" ? Check : Timer}
							label={
								copied === "time"
									? "Link copied"
									: "Copy link at current time"
							}
							onSelect={() =>
								copy("time", actions.onCopyLinkAtTime)
							}
						/>
						<div className="my-1 border-t border-border" />
						{actions.onPictureInPicture && (
							<MenuItem
								icon={PictureInPicture2}
								label="Picture in picture"
								onSelect={run(actions.onPictureInPicture)}
							/>
						)}
						<MenuItem
							icon={actions.fullscreen ? Minimize : Maximize}
							label={
								actions.fullscreen
									? "Exit full screen"
									: "Full screen"
							}
							hint="f"
							onSelect={run(actions.onToggleFullscreen)}
						/>
						{actions.onBookmarks && (
							<MenuItem
								icon={Bookmark}
								label="Bookmarks"
								onSelect={run(actions.onBookmarks)}
							/>
						)}
						<MenuItem
							icon={Info}
							label="Stream info"
							onSelect={run(actions.onStreamInfo)}
						/>
						<MenuItem
							icon={Keyboard}
							label="Keyboard shortcuts"
							hint="?"
							onSelect={run(actions.onShortcuts)}
						/>
					</>
				)}
			</div>
		</div>
	);
}

export const PLAYER_SHORTCUTS: Array<{ keys: string[]; action: string }> = [
	{ keys: ["Space", "k"], action: "Play or pause" },
	{ keys: ["←"], action: "Back 10 seconds" },
	{ keys: ["→"], action: "Forward 10 seconds" },
	{ keys: ["↑"], action: "Volume up" },
	{ keys: ["↓"], action: "Volume down" },
	{ keys: ["m"], action: "Mute or unmute" },
	{ keys: ["c"], action: "Subtitles on or off" },
	{ keys: ["["], action: "Subtitles 0.05 s earlier" },
	{ keys: ["]"], action: "Subtitles 0.05 s later" },
	{ keys: ["<"], action: "Slower" },
	{ keys: [">"], action: "Faster" },
	{ keys: [","], action: "Previous frame while paused" },
	{ keys: ["."], action: "Next frame while paused" },
	{ keys: ["s"], action: "Take a screenshot" },
	{ keys: ["f"], action: "Full screen" },
	{ keys: ["i"], action: "Stats on or off" },
	{ keys: ["?"], action: "Keyboard shortcuts" },
	{ keys: ["Esc"], action: "Close a menu, leave full screen, or go back" },
];

// The list of the player's keyboard shortcuts.
export function ShortcutsPanel({
	onClose,
	open = true,
}: {
	onClose: () => void;
	open?: boolean;
}) {
	const backdrop = useModalDismiss({
		onClose,
		closeOnOutsideClick: true,
		isOpen: open,
	});
	const closeRef = useRef<HTMLButtonElement>(null);
	useEffect(() => closeRef.current?.focus(), []);
	return (
		<div
			className="absolute inset-0 flex items-center justify-center p-6 bg-black/60"
			{...backdrop}
		>
			<div
				role="dialog"
				aria-label="Keyboard shortcuts"
				className="w-full max-w-lg bg-card text-card-foreground border border-border rounded-xl shadow-2xl p-4 space-y-3 overflow-y-auto"
				style={{ maxHeight: "calc(100% - 32px)" }}
			>
				<div className="flex items-center justify-between">
					<h2 className="font-semibold flex items-center gap-2">
						<Keyboard className="w-4 h-4" />
						Keyboard shortcuts
					</h2>
					<button
						ref={closeRef}
						type="button"
						onClick={onClose}
						className="p-1 rounded hover:bg-muted transition cursor-pointer"
						aria-label="Close keyboard shortcuts"
					>
						<X className="w-4 h-4" />
					</button>
				</div>
				<dl className="divide-y divide-border">
					{PLAYER_SHORTCUTS.map((shortcut) => (
						<div
							key={shortcut.action}
							className="flex items-center justify-between gap-4 py-1.5 text-sm"
						>
							<dt className="text-muted-foreground">
								{shortcut.action}
							</dt>
							<dd className="flex items-center gap-1">
								{shortcut.keys.map((key) => (
									<kbd
										key={key}
										className="px-1.5 py-0.5 rounded border border-border bg-muted text-xs font-mono"
									>
										{key}
									</kbd>
								))}
							</dd>
						</div>
					))}
				</dl>
			</div>
		</div>
	);
}
