export type Leg = {
  airline: string | null;
  flightNumber: string | null;
  departureAirport: string | null;
  departureName: string | null;
  departureTime: string | null;
  arrivalAirport: string | null;
  arrivalName: string | null;
  arrivalTime: string | null;
  durationMinutes: number | null;
  airplane: string | null;
  travelClass: string | null;
};
export type Flight = {
  id: string;
  date: string;
  price: number | null;
  currency: string;
  legs: Leg[];
  stops: number;
  durationMinutes: number | null;
};
export type Day = {
  date: string;
  flights: Flight[];
  updatedAt: string;
  cached: boolean;
};
export type Query = {
  origin: string;
  destination: string;
  adults: number;
  trip_type: "one_way";
};

export type DiscoveryResult = {
  sessionId: string;
  revision: number;
  startDate: string;
  endDate: string;
  days: Day[];
  errors: { date: string; message: string; code: number }[];
  sampledDates: string[];
  status: "ready" | "partial" | "complete";
  coverage: {
    searchedDates: string[];
    cachedDates: string[];
    staleDates: string[];
    totalDates: number;
    remainingDates: number;
    coverageRatio: number;
    canExpand: boolean;
  };
};
