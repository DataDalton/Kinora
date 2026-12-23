"use client";

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
	ArrowUpCircle,
	CalendarCheck,
	CalendarClock,
	Check,
	ChevronDown,
	Eye,
	EyeOff,
	type LucideIcon,
} from "lucide-react";
import ConfirmModal from "@/components/ConfirmModal";
import { usePermissions } from "@/contexts/PermissionContext";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { anchoredMenuStyle, menuContentHeight } from "@/lib/anchoredMenu";
import { api } from "@/lib/api";
import { invalidateMediaItem } from "@/lib/mediaQueries";

type MediaType = "movie" | "show" | "anime" | "album" | "artist" | "track";

// What a series downloads by itself while it is monitored. none is the same as not monitored.
export type SeriesChoice = "all" | "none" | "future" | "existing";

interface MonitoringState {
	monitored: boolean;
	upgradeAllowed: boolean | null;
	seriesChoice?: SeriesChoice;
}

interface MonitoringOptionsDropdownProps {
	mediaType: MediaType;
	mediaId: number;
	currentState: MonitoringState;
	onUpdate?: () => void;
	// monitoring picks what is downloaded that the library does not have yet. upgrades picks
	// whether the files it has are replaced by better ones.
	section: "monitoring" | "upgrades";
	// A movie series, whose mediaId is its TMDB collection id. mediaType movie names the
	// permission it needs.
	movieSeries?: boolean;
}

interface MenuOption {
	id: string;
	label: string;
	description: string;
	icon: LucideIcon;
	iconClass: string;
	buttonClass: string;
	active: boolean;
	pick: () => void;
}

const MUTED_BUTTON = "bg-muted text-muted-foreground hover:bg-muted/80";
const MONITORED_BUTTON = "bg-primary/20 text-primary hover:bg-primary/30";

const SINGLE_DESCRIPTIONS: Record<string, string> = {
	artist: "Downloads new albums as they come out",
};

// The missing count, such as 1 missing movie.
function missingText(count: number, movieSeries: boolean): string {
	const noun = movieSeries ? "movie" : "episode";
	return `${count} missing ${noun}${count === 1 ? "" : "s"}`;
}

export default function MonitoringOptionsDropdown({
	mediaType,
	mediaId,
	currentState,
	onUpdate,
	section,
	movieSeries = false,
}: MonitoringOptionsDropdownProps) {
	const [isOpen, setIsOpen] = useState(false);
	const [buttonRect, setButtonRect] = useState<DOMRect | null>(null);
	const [menuHeight, setMenuHeight] = useState(0);
	const [question, setQuestion] = useState<{
		choice: SeriesChoice;
		missing: number;
	} | null>(null);
	const buttonRef = useRef<HTMLButtonElement>(null);
	const menuRef = useRef<HTMLDivElement>(null);
	// Changing monitoring needs manage permission for the media type. Without it the
	// button shows the current state and does not open.
	const { canManage } = usePermissions();
	const canEdit = canManage(mediaType);
	const queryClient = useQueryClient();
	useModalDismiss({ isOpen, onClose: () => setIsOpen(false) });

	const isSeries =
		movieSeries || mediaType === "show" || mediaType === "anime";
	// Music lives under /music, and the anime path is singular while the others are plural.
	const endpoint = movieSeries
		? `/movies/series/${mediaId}/monitoring`
		: ["artist", "album", "track"].includes(mediaType)
			? `/music/${mediaType}s/${mediaId}/monitoring`
			: mediaType === "anime"
				? `/anime/${mediaId}/monitoring`
				: `/${mediaType}s/${mediaId}/monitoring`;

	const update = useMutation({
		meta: { errorTitle: "Couldn't change monitoring" },
		mutationFn: async (payload: Record<string, unknown>) =>
			(await api.put(endpoint, payload)).data,
		onSuccess: () => {
			// Monitoring cascades to seasons and episodes, and the library list and
			// dashboard show the monitored state, so every view of the item refetches.
			invalidateMediaItem(queryClient, mediaType, mediaId);
			if (movieSeries) {
				queryClient.invalidateQueries({ queryKey: ["movie-series"] });
			}
			onUpdate?.();
		},
	});

	const saveChoice = (choice: SeriesChoice) =>
		update.mutate({
			monitored: true,
			[mediaType === "anime" ? "episodeMonitoring" : "seasonMonitoring"]:
				choice,
		});

	// A choice that would start downloading missing movies or episodes asks before it is saved.
	const checkChoice = useMutation({
		meta: { errorTitle: "Couldn't change monitoring" },
		mutationFn: async (choice: SeriesChoice) =>
			(await api.get(`${endpoint}/missing`, { params: { choice } })).data
				.missing as number,
		onSuccess: (missing, choice) => {
			if (missing > 0) setQuestion({ choice, missing });
			else saveChoice(choice);
		},
	});

	const isPending = update.isPending || checkChoice.isPending;

	useEffect(() => {
		if (!isOpen) return;
		const handleMouseDown = (event: MouseEvent) => {
			const target = event.target as Node;
			if (
				menuRef.current?.contains(target) ||
				buttonRef.current?.contains(target)
			)
				return;
			setIsOpen(false);
		};
		const updateRect = () => {
			if (buttonRef.current)
				setButtonRect(buttonRef.current.getBoundingClientRect());
		};
		document.addEventListener("mousedown", handleMouseDown);
		window.addEventListener("scroll", updateRect, true);
		window.addEventListener("resize", updateRect);
		return () => {
			document.removeEventListener("mousedown", handleMouseDown);
			window.removeEventListener("scroll", updateRect, true);
			window.removeEventListener("resize", updateRect);
		};
	}, [isOpen]);

	const seriesChoice =
		currentState.monitored && isSeries
			? (currentState.seriesChoice ?? "all")
			: "none";
	const isOff = isSeries ? seriesChoice === "none" : !currentState.monitored;

	const offOption: MenuOption = {
		id: "off",
		label: "Not monitored",
		description: "Nothing downloads by itself",
		icon: EyeOff,
		iconClass: "text-muted-foreground",
		buttonClass: MUTED_BUTTON,
		active: isOff,
		pick: () => update.mutate({ monitored: false }),
	};

	const seriesOption = (
		choice: SeriesChoice,
		label: string,
		description: string,
		icon: LucideIcon,
	): MenuOption => ({
		id: choice,
		label,
		description,
		icon,
		iconClass: "text-primary",
		buttonClass: MONITORED_BUTTON,
		active: seriesChoice === choice,
		pick: () => checkChoice.mutate(choice),
	});

	const monitoringOptions = (): MenuOption[] => {
		if (!isSeries)
			return [
				offOption,
				{
					id: "on",
					label: "Monitored",
					description:
						SINGLE_DESCRIPTIONS[mediaType] ??
						"Downloads it if you don't have it yet",
					icon: Eye,
					iconClass: "text-primary",
					buttonClass: MONITORED_BUTTON,
					active: currentState.monitored,
					pick: () => update.mutate({ monitored: true }),
				},
			];
		const items = movieSeries ? "movies" : "episodes";
		return [
			offOption,
			seriesOption(
				"all",
				"Everything",
				`Downloads missing and new ${items}`,
				Eye,
			),
			seriesOption(
				"future",
				"New releases only",
				`Downloads ${items} released from now on`,
				CalendarClock,
			),
			seriesOption(
				"existing",
				"Already released only",
				`Downloads missing ${items} already out`,
				CalendarCheck,
			),
		];
	};

	const upgradeOption = (
		value: boolean | null,
		label: string,
		description: string,
		iconClass: string,
		buttonClass: string,
	): MenuOption => ({
		id: String(value),
		label,
		description,
		icon: ArrowUpCircle,
		iconClass,
		buttonClass,
		active: (currentState.upgradeAllowed ?? null) === value,
		pick: () => update.mutate({ upgradeAllowed: value }),
	});

	const options =
		section === "monitoring"
			? monitoringOptions()
			: [
					upgradeOption(
						null,
						"Profile Default",
						"Uses the media profile while monitored",
						"text-muted-foreground",
						MUTED_BUTTON,
					),
					upgradeOption(
						true,
						"Allowed",
						"Replaces files with better versions",
						"text-green-500",
						"bg-green-500/20 text-green-500 hover:bg-green-500/30",
					),
					upgradeOption(
						false,
						"Disabled",
						"Keeps the files you have",
						"text-destructive",
						"bg-destructive/20 text-destructive hover:bg-destructive/30",
					),
				];
	const current = options.find((option) => option.active) ?? options[0];
	const CurrentIcon = current.icon;

	const toggleMenu = () => {
		if (buttonRef.current)
			setButtonRect(buttonRef.current.getBoundingClientRect());
		setIsOpen(!isOpen);
	};

	return (
		<div className="relative">
			<button
				ref={buttonRef}
				onClick={toggleMenu}
				disabled={!canEdit || isPending}
				aria-haspopup="menu"
				aria-expanded={isOpen}
				className={`flex items-center gap-2 px-3 py-2 rounded-lg transition text-sm font-medium text-left cursor-pointer ${current.buttonClass}${
					canEdit ? "" : " opacity-50 disabled:cursor-not-allowed"
				}`}
			>
				{isPending ? (
					<div className="w-4 h-4 border-2 border-current border-t-transparent rounded-full animate-spin" />
				) : (
					<CurrentIcon className="w-4 h-4" />
				)}
				<span>{current.label}</span>
				<ChevronDown
					className={`w-4 h-4 transition-transform ${isOpen ? "rotate-180" : ""}`}
				/>
			</button>

			{isOpen &&
				buttonRect &&
				createPortal(
					<div
						ref={(menu) => {
							menuRef.current = menu;
							if (menu) setMenuHeight(menuContentHeight(menu));
						}}
						role="menu"
						aria-label={
							section === "monitoring"
								? "Monitoring"
								: "Quality Upgrades"
						}
						className="fixed z-50 p-2 bg-background rounded-lg border border-border shadow-xl overflow-y-auto"
						style={anchoredMenuStyle(buttonRect, {
							width: 320,
							maxHeight: 400,
							contentHeight: menuHeight,
							gap: 8,
						})}
					>
						{options.map((option) => {
							const Icon = option.icon;
							return (
								<button
									key={option.id}
									role="menuitemradio"
									aria-checked={option.active}
									onClick={() => {
										setIsOpen(false);
										if (!option.active) option.pick();
									}}
									className="w-full flex items-start gap-3 px-2 py-2 hover:bg-muted rounded-lg transition text-left cursor-pointer"
								>
									<Icon
										className={`w-4 h-4 mt-0.5 shrink-0 ${option.iconClass}`}
									/>
									<div className="flex-1">
										<p className="text-sm font-medium">
											{option.label}
										</p>
										<p className="text-xs text-muted-foreground">
											{option.description}
										</p>
									</div>
									{option.active && (
										<Check className="w-4 h-4 text-primary mt-0.5" />
									)}
								</button>
							);
						})}
					</div>,
					document.body,
				)}

			{question &&
				createPortal(
					<ConfirmModal
						isOpen
						title={`Download ${missingText(question.missing, movieSeries)}?`}
						message="Kinora will start looking for what you're missing and download it by itself."
						confirmText="Download"
						onConfirm={() => {
							saveChoice(question.choice);
							setQuestion(null);
						}}
						onCancel={() => setQuestion(null)}
					/>,
					document.body,
				)}
		</div>
	);
}
