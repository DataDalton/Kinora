"use client";

import { useEffect } from "react";
import Link from "next/link";
import { AlertTriangle } from "lucide-react";
import MessagePage from "@/components/MessagePage";

// Shown in place of a page that failed to draw. The menu around it keeps working.
export default function ErrorPage({
	error,
	reset,
}: {
	error: Error & { digest?: string };
	reset: () => void;
}) {
	useEffect(() => {
		console.error("The page failed to draw.", error);
	}, [error]);
	return (
		<MessagePage
			icon={<AlertTriangle className="w-16 h-16" />}
			title="This page ran into a problem"
			description="Trying again often fixes it. Nothing in your library was changed."
		>
			<button
				type="button"
				onClick={reset}
				className="px-6 py-3 bg-primary text-primary-foreground rounded hover:opacity-90 cursor-pointer"
			>
				Try Again
			</button>
			<Link
				href="/"
				className="px-6 py-3 bg-secondary text-secondary-foreground rounded hover:opacity-90"
			>
				Go to the Dashboard
			</Link>
		</MessagePage>
	);
}
