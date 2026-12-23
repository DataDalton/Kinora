import Link from "next/link";
import { Compass } from "lucide-react";
import MessagePage from "@/components/MessagePage";

export default function NotFound() {
	return (
		<MessagePage
			icon={<Compass className="w-16 h-16" />}
			title="Page not found"
			description="There is nothing at this address. The page may have moved, or the title may have been removed."
		>
			<Link
				href="/"
				className="px-6 py-3 bg-primary text-primary-foreground rounded hover:opacity-90"
			>
				Go to the Dashboard
			</Link>
			<Link
				href="/search"
				className="px-6 py-3 bg-secondary text-secondary-foreground rounded hover:opacity-90"
			>
				Search
			</Link>
		</MessagePage>
	);
}
