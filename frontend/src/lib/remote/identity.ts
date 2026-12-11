import type { DeviceKind } from "./types";

// One id per page load. A reloaded or duplicated tab registers as a new device, and the
// server removes the old one when its socket closes.
let pageDeviceId: string | null = null;

function randomId(): string {
	const scope = globalThis as { crypto?: Crypto };
	if (scope.crypto?.randomUUID) return scope.crypto.randomUUID();
	let value = "";
	while (value.length < 32) value += Math.random().toString(36).slice(2);
	return value.slice(0, 32);
}

export function currentDeviceId(): string {
	pageDeviceId ??= randomId();
	return pageDeviceId;
}

const TV_PATTERN =
	/SmartTV|SMART-TV|Tizen|Web0S|WebOS|NetCast|BRAVIA|AFT[A-Z]|Android TV|GoogleTV|CrKey|HbbTV|Roku|PlayStation|Xbox/i;
const PHONE_PATTERN =
	/iPhone|iPod|Android.+Mobile|Windows Phone|Mobile Safari/i;

export function detectDeviceKind(
	userAgent: string = typeof navigator !== "undefined"
		? navigator.userAgent
		: "",
): DeviceKind {
	if (TV_PATTERN.test(userAgent)) return "tv";
	if (PHONE_PATTERN.test(userAgent)) return "phone";
	return "browser";
}

const BROWSERS: Array<[RegExp, string]> = [
	[/Edg\//, "Edge"],
	[/OPR\/|Opera/, "Opera"],
	[/Firefox\//, "Firefox"],
	[/SamsungBrowser/, "Samsung Internet"],
	[/Chrome\//, "Chrome"],
	[/Safari\//, "Safari"],
];

const SYSTEMS: Array<[RegExp, string]> = [
	[/iPhone/, "iPhone"],
	[/iPad/, "iPad"],
	[/Tizen/, "Samsung TV"],
	[/Web0S|WebOS/, "LG TV"],
	[/AFT[A-Z]/, "Fire TV"],
	[/Android TV|GoogleTV/, "Android TV"],
	[/Android/, "Android"],
	[/Windows/, "Windows"],
	[/Mac OS X|Macintosh/, "Mac"],
	[/CrOS/, "ChromeOS"],
	[/Linux/, "Linux"],
];

// A readable name such as "Chrome on Windows" or "Samsung TV".
export function describeDevice(
	userAgent: string = typeof navigator !== "undefined"
		? navigator.userAgent
		: "",
): string {
	const system = SYSTEMS.find(([pattern]) => pattern.test(userAgent))?.[1];
	if (system && / TV$/.test(system)) return system;
	const browser = BROWSERS.find(([pattern]) => pattern.test(userAgent))?.[1];
	if (browser && system) return `${browser} on ${system}`;
	return browser ?? system ?? "Web browser";
}
