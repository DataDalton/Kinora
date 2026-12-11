import WatchPartyList from "@/components/party/WatchPartyList";

// The watch parties a viewer may join, opened from the Watch mode profile menu.
export default function WatchPartiesPage() {
	return (
		<div style={{ padding: "96px var(--watch-gutter) 48px" }}>
			<h1
				className="font-bold mb-2"
				style={{ fontSize: "clamp(1.75rem, 3vw, 2.75rem)" }}
			>
				Watch Parties
			</h1>
			<p className="text-muted-foreground mb-8">
				Watch together, each on your own screen
			</p>
			<WatchPartyList />
		</div>
	);
}
