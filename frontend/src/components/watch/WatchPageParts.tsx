"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import type { LucideIcon } from "lucide-react";

// Shared pieces of the Watch mode list pages, such as Up Later, Bookmarks and Clips: the
// page header, section headings, stat chips and the empty states.

export const watchPrimaryButton =
	"watch-focus inline-flex items-center justify-center gap-2 px-5 py-3 rounded-lg bg-primary text-primary-foreground font-semibold hover:opacity-90 transition cursor-pointer disabled:opacity-50";
export const watchSecondaryButton =
	"watch-focus inline-flex items-center justify-center gap-2 px-5 py-3 rounded-lg bg-muted font-semibold hover:bg-accent transition cursor-pointer disabled:opacity-50";
export const watchSmallButton =
	"watch-focus inline-flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-muted text-sm font-medium hover:bg-accent transition cursor-pointer disabled:opacity-50";
export const watchSmallPrimaryButton =
	"watch-focus inline-flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium hover:opacity-90 transition cursor-pointer disabled:opacity-50";
export const watchIconButton =
	"watch-focus inline-flex items-center justify-center p-2 rounded-lg bg-muted text-muted-foreground hover:bg-accent hover:text-foreground transition cursor-pointer disabled:opacity-50";
export const watchDropdownClass =
	"watch-focus w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-muted border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50";

// Padding of a Watch page below the top bar, the same on every secondary page.
export const WATCH_PAGE_PADDING = "96px var(--watch-gutter) 48px";

export interface WatchAction {
	href: string;
	label: string;
	icon: LucideIcon;
}

function IconBadge({
	icon: Icon,
	size,
}: {
	icon: LucideIcon;
	size: "large" | "small";
}) {
	const large = size === "large";
	return (
		<span
			className="inline-flex items-center justify-center flex-shrink-0 rounded-2xl bg-primary/10 text-primary"
			style={{ width: large ? 56 : 40, height: large ? 56 : 40 }}
			aria-hidden
		>
			<Icon className={large ? "w-7 h-7" : "w-5 h-5"} />
		</span>
	);
}

// The title row of a Watch page, with an icon, a line under the title and actions on the right.
export function WatchPageHeader({
	icon,
	title,
	description,
	children,
}: {
	icon: LucideIcon;
	title: string;
	description?: ReactNode;
	children?: ReactNode;
}) {
	return (
		<header className="flex flex-wrap items-end gap-6 mb-10">
			<div className="flex items-center gap-4 min-w-0">
				<IconBadge icon={icon} size="large" />
				<div className="min-w-0">
					<h1
						className="font-bold"
						style={{ fontSize: "clamp(1.75rem, 3vw, 2.75rem)" }}
					>
						{title}
					</h1>
					{description && (
						<div className="text-muted-foreground mt-1">
							{description}
						</div>
					)}
				</div>
			</div>
			{children && (
				<div className="flex flex-wrap items-center gap-3 ml-auto">
					{children}
				</div>
			)}
		</header>
	);
}

// The heading row of a section, with an optional count and controls on the right.
export function WatchSectionHeading({
	id,
	icon: Icon,
	title,
	count,
	children,
}: {
	id: string;
	icon: LucideIcon;
	title: string;
	count?: number;
	children?: ReactNode;
}) {
	return (
		<div className="flex flex-wrap items-center gap-4 mb-5">
			<h2
				id={id}
				className="font-semibold inline-flex items-center gap-3"
				style={{ fontSize: "clamp(1.25rem, 1.8vw, 1.75rem)" }}
			>
				<Icon className="w-6 h-6 text-primary" />
				{title}
				{count !== undefined && (
					<span className="px-2.5 py-0.5 rounded-full bg-muted text-sm font-medium text-muted-foreground tabular-nums">
						{count}
					</span>
				)}
			</h2>
			{children && (
				<div
					className="flex flex-wrap items-center gap-3"
					style={{ flex: "1 1 auto", justifyContent: "flex-end" }}
				>
					{children}
				</div>
			)}
		</div>
	);
}

// A figure with a label in the header of a page, such as "12 saved".
export function WatchStatChip({
	icon: Icon,
	children,
}: {
	icon: LucideIcon;
	children: ReactNode;
}) {
	return (
		<span className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-muted text-sm font-medium">
			<Icon className="w-4 h-4 text-muted-foreground" />
			{children}
		</span>
	);
}

function ActionLinks({
	actions,
	small,
}: {
	actions: WatchAction[];
	small: boolean;
}) {
	return (
		<div className="flex flex-wrap items-center justify-center gap-3">
			{actions.map((action, index) => {
				const Icon = action.icon;
				const className =
					index === 0
						? small
							? watchSmallPrimaryButton
							: watchPrimaryButton
						: small
							? watchSmallButton
							: watchSecondaryButton;
				return (
					<Link
						key={action.href}
						href={action.href}
						prefetch={false}
						className={className}
					>
						<Icon className={small ? "w-4 h-4" : "w-5 h-5"} />
						{action.label}
					</Link>
				);
			})}
		</div>
	);
}

// What a page or section shows when it has nothing to list. The full state fills the
// content area and centers in it, the compact one is a single row for a section beside
// others that have content. children go under the actions, or after them in a compact row.
export function WatchEmptyState({
	icon: Icon,
	title,
	text,
	actions = [],
	compact = false,
	children,
}: {
	icon: LucideIcon;
	title: string;
	text: ReactNode;
	actions?: WatchAction[];
	compact?: boolean;
	children?: ReactNode;
}) {
	if (compact) {
		return (
			<div className="flex flex-col md:flex-row md:items-center gap-4 p-5 rounded-2xl border border-dashed border-border bg-card">
				<IconBadge icon={Icon} size="small" />
				<div className="flex-1 min-w-0">
					<p className="font-semibold">{title}</p>
					<div className="text-sm text-muted-foreground">{text}</div>
				</div>
				{actions.length > 0 && <ActionLinks actions={actions} small />}
				{children}
			</div>
		);
	}
	return (
		<div
			className="flex flex-col items-center justify-center text-center gap-5 px-4 py-12"
			style={{ minHeight: "min(60vh, 640px)" }}
		>
			<span
				className="inline-flex items-center justify-center rounded-full bg-primary/10 text-primary"
				style={{ width: 96, height: 96 }}
				aria-hidden
			>
				<Icon className="w-12 h-12" />
			</span>
			<div className="space-y-2" style={{ maxWidth: 560 }}>
				<h2
					className="font-semibold"
					style={{ fontSize: "clamp(1.5rem, 2.2vw, 2.25rem)" }}
				>
					{title}
				</h2>
				<div className="text-lg text-muted-foreground">{text}</div>
			</div>
			{actions.length > 0 && (
				<ActionLinks actions={actions} small={false} />
			)}
			{children}
		</div>
	);
}

// A loading or error message centered in the content area.
export function WatchPageMessage({ children }: { children: ReactNode }) {
	return (
		<div
			className="flex flex-col items-center justify-center text-center gap-4 px-4"
			style={{ minHeight: "min(50vh, 480px)" }}
		>
			{children}
		</div>
	);
}
