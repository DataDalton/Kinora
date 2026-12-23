import type { ReactNode } from "react";

interface MessagePageProps {
	icon: ReactNode;
	title: string;
	description: string;
	children: ReactNode;
}

// A page holding one message and what to do next, for addresses and pages that do not work.
export default function MessagePage({
	icon,
	title,
	description,
	children,
}: MessagePageProps) {
	return (
		<div className="min-h-screen flex items-center justify-center p-4">
			<div className="bg-card text-card-foreground rounded-lg shadow border-2 border-border p-12 text-center max-w-md w-full">
				<div className="flex justify-center mb-4 text-muted-foreground">
					{icon}
				</div>
				<h1 className="text-2xl font-bold mb-4">{title}</h1>
				<p className="text-muted-foreground mb-6">{description}</p>
				<div className="flex flex-wrap justify-center gap-4">
					{children}
				</div>
			</div>
		</div>
	);
}
