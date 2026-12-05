import { apiJson } from "./http";
import type {
  AnalysisSettingsPayload,
  AnalysisSettingsRequest,
  CarUpsertRequest,
  CarsPayload,
  LanguagePayload,
  SpeedUnitPayload,
} from "./types";

export async function getSettingsLanguage(): Promise<LanguagePayload> {
  return await apiJson<LanguagePayload>({
    route: "GET /api/settings/language",
  });
}

export async function setSettingsLanguage(
  language: string,
): Promise<LanguagePayload> {
  return await apiJson<LanguagePayload>({
    route: "PUT /api/settings/language",
    json: { language },
  });
}

export async function getSettingsSpeedUnit(): Promise<SpeedUnitPayload> {
  return await apiJson<SpeedUnitPayload>({
    route: "GET /api/settings/speed-unit",
  });
}

export async function setSettingsSpeedUnit(
  speedUnit: string,
): Promise<SpeedUnitPayload> {
  return await apiJson<SpeedUnitPayload>({
    route: "PUT /api/settings/speed-unit",
    json: { speed_unit: speedUnit },
  });
}

export async function getAnalysisSettings(): Promise<AnalysisSettingsPayload> {
  return await apiJson<AnalysisSettingsPayload>({
    route: "GET /api/settings/analysis",
  });
}

export async function setAnalysisSettings(
  payload: AnalysisSettingsRequest,
): Promise<AnalysisSettingsPayload> {
  return await apiJson<AnalysisSettingsPayload>({
    route: "PUT /api/settings/analysis",
    json: payload,
  });
}

export async function getSettingsCars(): Promise<CarsPayload> {
  return await apiJson<CarsPayload>({ route: "GET /api/settings/cars" });
}

export async function addSettingsCar(
  car: CarUpsertRequest,
): Promise<CarsPayload> {
  return await apiJson<CarsPayload>({
    route: "POST /api/settings/cars",
    json: car,
  });
}

export async function updateSettingsCar(
  carId: string,
  car: CarUpsertRequest,
): Promise<CarsPayload> {
  return await apiJson<CarsPayload>({
    route: "PUT /api/settings/cars/{car_id}",
    params: { car_id: carId },
    json: car,
  });
}

export async function deleteSettingsCar(carId: string): Promise<CarsPayload> {
  return await apiJson<CarsPayload>({
    route: "DELETE /api/settings/cars/{car_id}",
    params: { car_id: carId },
  });
}

export async function setActiveSettingsCar(
  carId: string,
): Promise<CarsPayload> {
  return await apiJson<CarsPayload>({
    route: "PUT /api/settings/cars/active",
    json: { car_id: carId },
  });
}
