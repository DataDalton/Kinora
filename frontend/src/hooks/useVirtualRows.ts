"use client";

import { useLayoutEffect, useReducer, useState } from "react";
import { flushSync } from "react-dom";
import {
	elementScroll,
	observeElementOffset,
	observeElementRect,
	Virtualizer,
	type VirtualItem,
} from "@tanstack/react-virtual";

export interface VirtualRowsOptions {
	count: number;
	getScrollElement: () => Element | null;
	estimateSize: (index: number) => number;
	overscan?: number;
}

export interface VirtualRows {
	// The rows inside the scrolled window plus the overscan, in order.
	virtualItems: VirtualItem[];
	// Height of every row together, for the spacer that holds the scroll range.
	totalSize: number;
	// Ref callback that measures a rendered row, read through its data-index attribute.
	measureElement: (element: Element | null) => void;
}

// Virtualizes a vertical list inside a scrolling element, as useVirtualizer from
// @tanstack/react-virtual does. useVirtualizer hands back one long-lived instance whose
// getters React Compiler would memoize, so the rows would go stale while scrolling. This hook
// reads the rows and total size on every render and returns them as plain values, so
// components that use it can be compiled and memoized safely.
export function useVirtualRows({
	count,
	getScrollElement,
	estimateSize,
	overscan,
}: VirtualRowsOptions): VirtualRows {
	// Kept out of React Compiler memoization, so the rows are read again on every render.
	"use no memo";
	const [, rerender] = useReducer((version: number) => version + 1, 0);
	const rowOptions = {
		count,
		getScrollElement,
		estimateSize,
		overscan,
		observeElementRect,
		observeElementOffset,
		scrollToFn: elementScroll,
	};

	const [{ virtualizer, measureElement, onChange }] = useState(() => {
		// True while a row is measured from its ref callback, where flushSync is not allowed.
		let measuring = false;
		const notify = (
			_instance: Virtualizer<Element, Element>,
			sync: boolean,
		) => {
			if (sync && !measuring) flushSync(rerender);
			else rerender();
		};
		const created = new Virtualizer<Element, Element>({
			...rowOptions,
			onChange: notify,
		});
		const measure = (element: Element | null) => {
			measuring = true;
			try {
				created.measureElement(element);
			} finally {
				measuring = false;
			}
		};
		return {
			virtualizer: created,
			measureElement: measure,
			onChange: notify,
		};
	});
	virtualizer.setOptions({ ...rowOptions, onChange });

	useLayoutEffect(() => virtualizer._didMount(), [virtualizer]);
	useLayoutEffect(() => virtualizer._willUpdate());

	return {
		virtualItems: virtualizer.getVirtualItems(),
		totalSize: virtualizer.getTotalSize(),
		measureElement,
	};
}
