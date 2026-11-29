import { apiJson } from "./http";
import type {
  AnalysisSettingsPayload,
  AnalysisSettingsRequest,
  CarUpsertRequest,
  CarsPayload,
  LanguagePayload,
  SpeedUnitPayload,
} from "./types";

const JSON_HEADERS: HeadersInit = { "Content-Type": "application/json" };

export async function getSettingsLanguage(): Promise<LanguagePayload> {
  return await apiJson<LanguagePayload>("/api/settings/language");
}

export async function setSettingsLanguage(
  language: string,
): Promise<LanguagePayload> {
  return await apiJson<LanguagePayload>("/api/settings/language", {
    method: "PUT",
    headers: JSON_HEADERS,
    body: JSON.stringify({ language }),
  });
}

export async function getSettingsSpeedUnit(): Promise<SpeedUnitPayload> {
  return await apiJson<SpeedUnitPayload>("/api/settings/speed-unit");
}

export async function setSettingsSpeedUnit(
  speedUnit: string,
): Promise<SpeedUnitPayload> {
  return await apiJson<SpeedUnitPayload>("/api/settings/speed-unit", {
    method: "PUT",
    headers: JSON_HEADERS,
    body: JSON.stringify({ speed_unit: speedUnit }),
  });
}

export async function getAnalysisSettings(): Promise<AnalysisSettingsPayload> {
  return await apiJson<AnalysisSettingsPayload>("/api/settings/analysis");
}

export async function setAnalysisSettings(
  payload: AnalysisSettingsRequest,
): Promise<AnalysisSettingsPayload> {
  return await apiJson<AnalysisSettingsPayload>("/api/settings/analysis", {
    method: "PUT",
    headers: JSON_HEADERS,
    body: JSON.stringify(payload),
  });
}

export async function getSettingsCars(): Promise<CarsPayload> {
  return await apiJson<CarsPayload>("/api/settings/cars");
}

export async function addSettingsCar(
  car: CarUpsertRequest,
): Promise<CarsPayload> {
  return await apiJson<CarsPayload>("/api/settings/cars", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(car),
  });
}

export async function updateSettingsCar(
  carId: string,
  car: CarUpsertRequest,
): Promise<CarsPayload> {
  return await apiJson<CarsPayload>(
    `/api/settings/cars/${encodeURIComponent(carId)}`,
    {
      method: "PUT",
      headers: JSON_HEADERS,
      body: JSON.stringify(car),
    },
  );
}

export async function deleteSettingsCar(carId: string): Promise<CarsPayload> {
  return await apiJson<CarsPayload>(
    `/api/settings/cars/${encodeURIComponent(carId)}`,
    {
      method: "DELETE",
    },
  );
}

export async function setActiveSettingsCar(
  carId: string,
): Promise<CarsPayload> {
  return await apiJson<CarsPayload>("/api/settings/cars/active", {
    method: "PUT",
    headers: JSON_HEADERS,
    body: JSON.stringify({ car_id: carId }),
  });
}
