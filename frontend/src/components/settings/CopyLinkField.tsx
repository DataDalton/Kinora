"use client";

import { useState } from "react";
import { Check, Copy } from "lucide-react";

// A read-only link with a copy button. The link is shown once, since the server keeps
// only a hash of its token.
export default function CopyLinkField({ path }: { path: string }) {
	const [copied, setCopied] = useState(false);
	const link = `${window.location.origin}${path}`;

	const copy = () => {
		void navigator.clipboard?.writeText(link).then(
			() => {
				setCopied(true);
				window.setTimeout(() => setCopied(false), 1500);
			},
			() => {},
		);
	};

	return (
		<div className="space-y-2">
			<div className="flex gap-2">
				<input
					readOnly
					value={link}
					onFocus={(e) => e.target.select()}
					className="min-w-0 flex-1 px-3 py-2 border border-border bg-muted text-foreground rounded-lg text-sm font-mono"
				/>
				<button
					type="button"
					onClick={copy}
					aria-label="Copy link"
					className="shrink-0 inline-flex items-center gap-2 px-3 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition cursor-pointer text-sm"
				>
					{copied ? (
						<Check className="w-4 h-4" />
					) : (
						<Copy className="w-4 h-4" />
					)}
					{copied ? "Copied" : "Copy"}
				</button>
			</div>
			<p className="text-xs text-muted-foreground">
				This link is shown only now. It works once.
			</p>
		</div>
	);
}
