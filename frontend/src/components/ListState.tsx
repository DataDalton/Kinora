"use client";

import type { ReactNode } from "react";
import { AlertTriangle, RefreshCw } from "lucide-react";
import { apiErrorMessage } from "@/lib/apiError";

// Whether a load failed because the item does not exist, or its address is no item at all.
export function isMissing(error: unknown): boolean {
	const status = (error as { response?: { status?: number } } | null)
		?.response?.status;
	return status === 404 || status === 422;
}

interface LoadErrorProps {
	// What could not be loaded, such as "your movies".
	what: string;
	error: unknown;
	onRetry: () => void;
	isRetrying?: boolean;
}

// A load that failed, with the server's reason and a way to try again.
export function LoadError({
	what,
	error,
	onRetry,
	isRetrying = false,
}: LoadErrorProps) {
	return (
		<div role="alert" className="text-center py-12 px-4">
			<AlertTriangle className="w-16 h-16 mx-auto mb-4 text-destructive opacity-50" />
			<p className="font-semibold mb-2">Couldn&apos;t load {what}</p>
			<p className="text-sm text-muted-foreground mb-4">
				{apiErrorMessage(error, "The server didn't answer. Try again.")}
			</p>
			<button
				type="button"
				onClick={onRetry}
				disabled={isRetrying}
				className="inline-flex items-center gap-2 px-6 py-3 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer disabled:opacity-50"
			>
				<RefreshCw
					className={`w-5 h-5 ${isRetrying ? "animate-spin" : ""}`}
				/>
				Retry
			</button>
		</div>
	);
}

interface EmptyStateProps {
	icon: ReactNode;
	title: string;
	description?: string;
	children?: ReactNode;
}

// An empty list, with the actions that would fill it as children.
export function EmptyState({
	icon,
	title,
	description,
	children,
}: EmptyStateProps) {
	return (
		<div className="text-center py-12 px-4">
			<div className="flex justify-center mb-4 text-muted-foreground opacity-50">
				{icon}
			</div>
			<p className="font-semibold mb-2">{title}</p>
			{description && (
				<p className="text-sm text-muted-foreground mb-4">
					{description}
				</p>
			)}
			{children && (
				<div className="flex flex-wrap justify-center gap-3">
					{children}
				</div>
			)}
		</div>
	);
}
