"use client";

import {
	useEffect,
	useId,
	useRef,
	useState,
	type CSSProperties,
	type KeyboardEvent,
	type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useModalDismiss } from "@/hooks/useModalDismiss";

export interface SelectOption<T extends string | number> {
	value: T;
	label: string;
	description?: ReactNode;
	icon?: LucideIcon;
	disabled?: boolean;
}

interface SelectDropdownProps<T extends string | number> {
	value: T;
	options: SelectOption<T>[];
	onChange: (value: T) => void;
	disabled?: boolean;
	// Classes for the button, replacing the default field look, such as a fixed width.
	className?: string;
	// Shown on the button when the value matches no option.
	placeholder?: string;
	id?: string;
	ariaLabel?: string;
	// Width of the open list. It defaults to the button's width.
	menuWidth?: number;
}

const DEFAULT_BUTTON_CLASS =
	"w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50";

// Space kept between the button and the list, and between the list and the window edge.
const MENU_GAP = 4;
const EDGE_GAP = 16;
const MENU_MAX_HEIGHT = 320;
const MENU_MIN_HEIGHT = 150;

// A select in the style of the other app menus. The list opens in a portal so dialogs and
// scrolling cards do not clip it. Arrow keys, Home, End, Enter and Space work on the
// button, Escape and a click outside close the list.
export default function SelectDropdown<T extends string | number>({
	value,
	options,
	onChange,
	disabled = false,
	className = DEFAULT_BUTTON_CLASS,
	placeholder = "Select",
	id,
	ariaLabel,
	menuWidth,
}: SelectDropdownProps<T>) {
	const [isOpen, setIsOpen] = useState(false);
	const [activeIndex, setActiveIndex] = useState(-1);
	const [buttonRect, setButtonRect] = useState<DOMRect | null>(null);
	const buttonRef = useRef<HTMLButtonElement>(null);
	const menuRef = useRef<HTMLDivElement>(null);
	const listId = useId();

	const selectedIndex = options.findIndex((option) => option.value === value);
	const selected = selectedIndex >= 0 ? options[selectedIndex] : undefined;

	useModalDismiss({ isOpen, onClose: () => setIsOpen(false) });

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

	// Keeps the highlighted option in view while the arrow keys move it.
	useEffect(() => {
		if (!isOpen || activeIndex < 0) return;
		const element = document.getElementById(`${listId}-${activeIndex}`);
		element?.scrollIntoView({ block: "nearest" });
	}, [isOpen, activeIndex, listId]);

	const enabledIndexes = options
		.map((option, index) => (option.disabled ? -1 : index))
		.filter((index) => index >= 0);

	const open = () => {
		if (disabled || !buttonRef.current) return;
		setButtonRect(buttonRef.current.getBoundingClientRect());
		setActiveIndex(
			selectedIndex >= 0 && !options[selectedIndex].disabled
				? selectedIndex
				: (enabledIndexes[0] ?? -1),
		);
		setIsOpen(true);
	};

	const choose = (index: number) => {
		const option = options[index];
		if (!option || option.disabled) return;
		setIsOpen(false);
		buttonRef.current?.focus();
		if (option.value !== value) onChange(option.value);
	};

	const moveActive = (step: number) => {
		if (enabledIndexes.length === 0) return;
		const position = enabledIndexes.indexOf(activeIndex);
		const next =
			position < 0
				? 0
				: Math.min(
						enabledIndexes.length - 1,
						Math.max(0, position + step),
					);
		setActiveIndex(enabledIndexes[next]);
	};

	const handleKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
		if (disabled) return;
		if (!isOpen) {
			if (["ArrowDown", "ArrowUp", "Enter", " "].includes(event.key)) {
				event.preventDefault();
				open();
			}
			return;
		}
		switch (event.key) {
			case "ArrowDown":
				event.preventDefault();
				moveActive(1);
				break;
			case "ArrowUp":
				event.preventDefault();
				moveActive(-1);
				break;
			case "Home":
				event.preventDefault();
				if (enabledIndexes.length) setActiveIndex(enabledIndexes[0]);
				break;
			case "End":
				event.preventDefault();
				if (enabledIndexes.length)
					setActiveIndex(enabledIndexes[enabledIndexes.length - 1]);
				break;
			case "Enter":
			case " ":
				event.preventDefault();
				choose(activeIndex);
				break;
			case "Tab":
				setIsOpen(false);
				break;
		}
	};

	const menuStyle = (): CSSProperties => {
		if (!buttonRect) return {};
		const spaceBelow = window.innerHeight - buttonRect.bottom - EDGE_GAP;
		const spaceAbove = buttonRect.top - EDGE_GAP;
		const above = spaceBelow < MENU_MIN_HEIGHT && spaceAbove > spaceBelow;
		const room = above ? spaceAbove : spaceBelow;
		return {
			left: buttonRect.left,
			width: menuWidth ?? buttonRect.width,
			maxHeight: Math.max(Math.min(room, MENU_MAX_HEIGHT), 120),
			...(above
				? { bottom: window.innerHeight - buttonRect.top + MENU_GAP }
				: { top: buttonRect.bottom + MENU_GAP }),
		};
	};

	const SelectedIcon = selected?.icon;

	const menu =
		isOpen && buttonRect && typeof document !== "undefined"
			? createPortal(
					<div
						ref={menuRef}
						id={listId}
						role="listbox"
						aria-label={ariaLabel}
						className="fixed z-[80] bg-background rounded-lg border border-border shadow-xl overflow-y-auto p-1"
						style={menuStyle()}
					>
						{options.map((option, index) => {
							const Icon = option.icon;
							const isSelected = index === selectedIndex;
							return (
								<div
									key={String(option.value)}
									id={`${listId}-${index}`}
									role="option"
									aria-selected={isSelected}
									aria-disabled={option.disabled || undefined}
									onMouseEnter={() =>
										!option.disabled &&
										setActiveIndex(index)
									}
									onMouseDown={(event) =>
										event.preventDefault()
									}
									onClick={() => choose(index)}
									className={`w-full flex items-start gap-3 px-2 py-2 rounded-lg transition text-left ${
										option.disabled
											? "opacity-50"
											: "cursor-pointer"
									} ${index === activeIndex ? "bg-muted" : ""}`}
								>
									{Icon && (
										<Icon className="w-4 h-4 mt-0.5 text-muted-foreground flex-shrink-0" />
									)}
									<div className="flex-1 min-w-0">
										<p className="text-sm">
											{option.label}
										</p>
										{option.description && (
											<p className="text-xs text-muted-foreground">
												{option.description}
											</p>
										)}
									</div>
									{isSelected && (
										<Check className="w-4 h-4 text-primary mt-0.5 flex-shrink-0" />
									)}
								</div>
							);
						})}
					</div>,
					document.body,
				)
			: null;

	return (
		<>
			<button
				ref={buttonRef}
				id={id}
				type="button"
				disabled={disabled}
				aria-haspopup="listbox"
				aria-expanded={isOpen}
				aria-controls={isOpen ? listId : undefined}
				aria-activedescendant={
					isOpen && activeIndex >= 0
						? `${listId}-${activeIndex}`
						: undefined
				}
				aria-label={ariaLabel}
				onClick={() => (isOpen ? setIsOpen(false) : open())}
				onKeyDown={handleKeyDown}
				className={className}
			>
				<span className="flex items-center gap-2 min-w-0">
					{SelectedIcon && (
						<SelectedIcon className="w-4 h-4 text-muted-foreground flex-shrink-0" />
					)}
					<span className="truncate">
						{selected ? selected.label : placeholder}
					</span>
				</span>
				<ChevronDown
					className={`w-4 h-4 flex-shrink-0 text-muted-foreground transition-transform ${isOpen ? "rotate-180" : ""}`}
				/>
			</button>
			{menu}
		</>
	);
}
