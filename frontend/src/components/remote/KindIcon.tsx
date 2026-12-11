import { Cast, Monitor, Smartphone, Tv, type LucideIcon } from "lucide-react";
import type { RemoteController } from "@/lib/remote/controllers";

const KIND_ICONS: Record<RemoteController["kind"], LucideIcon> = {
	browser: Monitor,
	tv: Tv,
	phone: Smartphone,
	chromecast: Cast,
};

// The icon for a device kind, a browser monitor for kinds without their own icon.
export function KindIcon({
	kind,
	className,
}: {
	kind: RemoteController["kind"];
	className?: string;
}) {
	const Icon = KIND_ICONS[kind] ?? Monitor;
	return <Icon className={className} />;
}
