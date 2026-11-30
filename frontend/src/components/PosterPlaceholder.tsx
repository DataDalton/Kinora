import { Film } from "lucide-react";

// Stands in for a poster that has no image, with the same muted box and film icon as the
// season list placeholders.
export default function PosterPlaceholder({
	className = "",
}: {
	className?: string;
}) {
	return (
		<div
			className={`bg-muted flex items-center justify-center ${className}`}
		>
			<Film className="w-10 h-10 text-muted-foreground" />
		</div>
	);
}
