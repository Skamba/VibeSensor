import { apiJson } from "./http";
import type { CarLibraryBrandsPayload, CarLibraryModelsPayload } from "./types";

export async function getCarLibraryBrands(): Promise<CarLibraryBrandsPayload> {
  return await apiJson<CarLibraryBrandsPayload>({
    route: "GET /api/car-library/brands",
  });
}

/** Every library model of the brand, each naming its body type. */
export async function getCarLibraryModels(
  brand: string,
): Promise<CarLibraryModelsPayload> {
  return await apiJson<CarLibraryModelsPayload>({
    route: "GET /api/car-library/models",
    query: { brand },
  });
}
