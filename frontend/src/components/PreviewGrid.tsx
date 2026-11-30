"use client";

import { type ReactNode, useEffect, useRef, useState } from "react";
import { posterGridStyle } from "@/lib/pageLayout";

// Shown before the grid has been measured, the count of a two-row preview at six columns.
const UNMEASURED_COUNT = 12;

// Whole rows of the given count for a grid with this many columns and items. A preview
// never ends in a partly filled row, unless the items do not fill even one row.
export function previewCount(
	itemCount: number,
	columns: number,
	rows: number,
): number {
	if (columns <= 0) return Math.min(itemCount, UNMEASURED_COUNT);
	const fullRows = Math.min(rows, Math.floor(itemCount / columns));
	return fullRows > 0 ? fullRows * columns : itemCount;
}

// A poster grid that shows a fixed number of whole rows, however many columns the width allows.
export default function PreviewGrid<T>({
	items,
	rows = 2,
	renderItem,
}: {
	items: T[];
	rows?: number;
	renderItem: (item: T) => ReactNode;
}) {
	const gridRef = useRef<HTMLDivElement>(null);
	const [columns, setColumns] = useState(0);

	useEffect(() => {
		const grid = gridRef.current;
		if (!grid) return;
		const measure = () => {
			const tracks = getComputedStyle(grid)
				.gridTemplateColumns.split(" ")
				.filter(Boolean).length;
			setColumns(tracks);
		};
		measure();
		const observer = new ResizeObserver(measure);
		observer.observe(grid);
		return () => observer.disconnect();
	}, []);

	return (
		<div ref={gridRef} className="grid gap-4" style={posterGridStyle}>
			{items
				.slice(0, previewCount(items.length, columns, rows))
				.map(renderItem)}
		</div>
	);
}
