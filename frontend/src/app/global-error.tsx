"use client";

import { useEffect } from "react";
import { AlertTriangle } from "lucide-react";
import MessagePage from "@/components/MessagePage";
import "./globals.css";

// Shown when the frame around every page failed, so it brings its own document. The links are
// plain, because the app's own navigation is part of what failed.
export default function GlobalError({
	error,
	reset,
}: {
	error: Error & { digest?: string };
	reset: () => void;
}) {
	useEffect(() => {
		console.error("The app failed to draw.", error);
	}, [error]);
	return (
		<html lang="en" className="dark">
			<body>
				<MessagePage
					icon={<AlertTriangle className="w-16 h-16" />}
					title="Kinora ran into a problem"
					description="Trying again often fixes it. Nothing in your library was changed."
				>
					<button
						type="button"
						onClick={reset}
						className="px-6 py-3 bg-primary text-primary-foreground rounded hover:opacity-90 cursor-pointer"
					>
						Try Again
					</button>
					<button
						type="button"
						onClick={() => window.location.assign("/")}
						className="px-6 py-3 bg-secondary text-secondary-foreground rounded hover:opacity-90 cursor-pointer"
					>
						Go to the Dashboard
					</button>
				</MessagePage>
			</body>
		</html>
	);
}
