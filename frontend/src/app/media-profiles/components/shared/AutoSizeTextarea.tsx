"use client";

import { useLayoutEffect, useRef, type TextareaHTMLAttributes } from "react";

// A textarea whose height follows its content, so a long naming format shows every line at any
// width. The rows prop sets the minimum height.
export default function AutoSizeTextarea(
	props: TextareaHTMLAttributes<HTMLTextAreaElement>,
) {
	const ref = useRef<HTMLTextAreaElement>(null);

	useLayoutEffect(() => {
		const element = ref.current;
		if (!element) return;
		const fitContent = () => {
			// Resetting first lets the box shrink when text is removed or the width grows.
			element.style.height = "auto";
			const border = element.offsetHeight - element.clientHeight;
			element.style.height = `${element.scrollHeight + border}px`;
		};
		fitContent();
		// A width change rewraps the text, so the height is measured again.
		let lastWidth = element.clientWidth;
		const observer = new ResizeObserver(() => {
			if (element.clientWidth === lastWidth) return;
			lastWidth = element.clientWidth;
			fitContent();
		});
		observer.observe(element);
		return () => observer.disconnect();
	}, [props.value]);

	return <textarea ref={ref} {...props} />;
}
