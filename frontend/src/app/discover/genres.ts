import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

// One genre Discover offers, from GET /discover/genres in display order.
export interface DiscoverGenre {
	key: string;
	// The short name on its Discover card.
	label: string;
	// The title of its own page.
	name: string;
	description: string;
}

// Gradients for the genre pages, given out in the order the backend lists the genres.
const GENRE_GRADIENTS = [
	"from-red-500 to-orange-600",
	"from-yellow-500 to-amber-600",
	"from-purple-500 to-pink-600",
	"from-blue-500 to-cyan-600",
	"from-gray-700 to-gray-900",
	"from-pink-400 to-rose-600",
];
const UNKNOWN_GRADIENT = "from-gray-500 to-gray-700";

// The gradient for the genre at this position in the backend's list, or the gray one when it is not listed.
export function genreColor(index: number): string {
	return index < 0
		? UNKNOWN_GRADIENT
		: GENRE_GRADIENTS[index % GENRE_GRADIENTS.length];
}

export function useDiscoverGenres() {
	return useQuery({
		queryKey: ["discover", "genres"],
		queryFn: async () => {
			const response = await api.get("/discover/genres");
			return response.data as DiscoverGenre[];
		},
		staleTime: Infinity,
	});
}
