"use client";

import { formatSizeInput, parseSizeInput } from "@/lib/format";

// Largest value the sliders reach, in megabytes. Larger limits can still be typed.
const SLIDER_MAX_MB = 102400;

interface SizeLimitFieldsProps {
	// Limits in megabytes. Zero or null means the limit is not applied.
	minSize: number | null;
	maxSize: number | null;
	onChange: (minSize: number, maxSize: number | null) => void;
	// What one limit applies to, such as "movie" or "TV episode".
	itemLabel: string;
}

// The minimum and maximum size pair every media type's Size tab shows, with the same
// labels and the same rule that the maximum never drops below the minimum.
export default function SizeLimitFields({
	minSize,
	maxSize,
	onChange,
	itemLabel,
}: SizeLimitFieldsProps) {
	const setMin = (newMin: number) =>
		onChange(newMin, maxSize && maxSize < newMin ? newMin : maxSize);
	const setMax = (newMax: number) =>
		onChange(minSize || 0, Math.max(newMax, minSize || 0));

	return (
		<div className="grid grid-cols-1 md:grid-cols-2 gap-4">
			<div>
				<label className="block text-sm font-semibold mb-2">
					Minimum Size
				</label>
				<div className="space-y-2">
					<input
						type="range"
						min="0"
						max={SLIDER_MAX_MB}
						step="100"
						value={minSize || 0}
						onChange={(e) => setMin(parseInt(e.target.value))}
						className="w-full h-2 bg-background rounded-lg appearance-none cursor-pointer accent-primary"
						aria-label="Minimum size slider"
					/>
					<input
						type="text"
						value={formatSizeInput(minSize || 0)}
						onChange={(e) => setMin(parseSizeInput(e.target.value))}
						className="w-full px-4 py-2.5 border-input bg-background text-foreground border rounded-lg focus:ring-2 focus:ring-primary"
						placeholder="e.g., 500 MB or 2 GB"
						aria-label="Minimum size"
					/>
				</div>
				<p className="text-xs text-muted-foreground mt-1">
					Minimum file size per {itemLabel}
				</p>
			</div>

			<div>
				<label className="block text-sm font-semibold mb-2">
					Maximum Size
				</label>
				<div className="space-y-2">
					<input
						type="range"
						min={minSize || 0}
						max={SLIDER_MAX_MB}
						step="100"
						value={maxSize || minSize || 0}
						onChange={(e) => setMax(parseInt(e.target.value))}
						className="w-full h-2 bg-background rounded-lg appearance-none cursor-pointer accent-primary"
						aria-label="Maximum size slider"
					/>
					<input
						type="text"
						value={formatSizeInput(maxSize || 0)}
						onChange={(e) => setMax(parseSizeInput(e.target.value))}
						className="w-full px-4 py-2.5 border-input bg-background text-foreground border rounded-lg focus:ring-2 focus:ring-primary"
						placeholder="e.g., 5 GB or 5000 MB"
						aria-label="Maximum size"
					/>
				</div>
				<p className="text-xs text-muted-foreground mt-1">
					Maximum file size per {itemLabel}
				</p>
			</div>
		</div>
	);
}
