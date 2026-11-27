// Generated from vibesensor.report (tools/config/generate_history_fixtures.py)
// Do not edit manually; run make sync-contracts

import type { components } from "../../src/generated/http_api_contracts";

type Diagram = components["schemas"]["HistoryOwnerDiagramResponse"];
type Checks = components["schemas"]["HistoryChecksResponse"];

/** History's car diagrams, as the History API sends them. */
export const CAR_DIAGRAM_LAYOUTS = {
  "wheelFault": {
    "width": 62.0,
    "height": 112.0,
    "front_label": "FRONT",
    "label_font_mm": 3.7,
    "body": {
      "x": 14.879999999999999,
      "y": 9.0,
      "width": 32.24,
      "height": 94.0
    },
    "body_radius": 9.0272,
    "windows": [
      {
        "x": 20.6832,
        "y": 37.2,
        "width": 20.6336,
        "height": 6.579999999999998
      },
      {
        "x": 21.328,
        "y": 78.56,
        "width": 19.343999999999998,
        "height": 4.700000000000003
      }
    ],
    "zone": null,
    "wheels": [
      {
        "code": "front_left_wheel",
        "x": 15.904,
        "y": 22.8,
        "width": 4.4,
        "height": 10,
        "highlighted": true
      },
      {
        "code": "front_right_wheel",
        "x": 41.696,
        "y": 22.8,
        "width": 4.4,
        "height": 10,
        "highlighted": false
      },
      {
        "code": "rear_left_wheel",
        "x": 15.904,
        "y": 79.2,
        "width": 4.4,
        "height": 10,
        "highlighted": false
      },
      {
        "code": "rear_right_wheel",
        "x": 41.696,
        "y": 79.2,
        "width": 4.4,
        "height": 10,
        "highlighted": false
      }
    ],
    "markers": [
      {
        "code": "front_left_wheel",
        "label": "front-left wheel",
        "value": "118 mg",
        "cx": 18.104,
        "cy": 27.8,
        "r": 4.0,
        "strongest": true,
        "text": {
          "x": 13.379999999999999,
          "y": 29.095,
          "anchor": "end"
        },
        "leader": null
      },
      {
        "code": "trunk",
        "label": "boot",
        "value": "2.3 mg",
        "cx": 31.0,
        "cy": 93.60000000000001,
        "r": 1.6480000000000001,
        "strongest": false,
        "text": {
          "x": 48.620000000000005,
          "y": 94.89500000000001,
          "anchor": "start"
        },
        "leader": {
          "x1": 31.0,
          "y1": 93.60000000000001,
          "x2": 48.02,
          "y2": 93.60000000000001
        }
      }
    ]
  },
  "noVibration": {
    "width": 62.0,
    "height": 112.0,
    "front_label": "FRONT",
    "label_font_mm": 3.7,
    "body": {
      "x": 14.879999999999999,
      "y": 9.0,
      "width": 32.24,
      "height": 94.0
    },
    "body_radius": 9.0272,
    "windows": [
      {
        "x": 20.6832,
        "y": 37.2,
        "width": 20.6336,
        "height": 6.579999999999998
      },
      {
        "x": 21.328,
        "y": 78.56,
        "width": 19.343999999999998,
        "height": 4.700000000000003
      }
    ],
    "zone": null,
    "wheels": [
      {
        "code": "front_left_wheel",
        "x": 15.904,
        "y": 22.8,
        "width": 4.4,
        "height": 10,
        "highlighted": false
      },
      {
        "code": "front_right_wheel",
        "x": 41.696,
        "y": 22.8,
        "width": 4.4,
        "height": 10,
        "highlighted": false
      },
      {
        "code": "rear_left_wheel",
        "x": 15.904,
        "y": 79.2,
        "width": 4.4,
        "height": 10,
        "highlighted": false
      },
      {
        "code": "rear_right_wheel",
        "x": 41.696,
        "y": 79.2,
        "width": 4.4,
        "height": 10,
        "highlighted": false
      }
    ],
    "markers": [
      {
        "code": "front_left_wheel",
        "label": "front-left wheel",
        "value": "",
        "cx": 18.104,
        "cy": 27.8,
        "r": 1.6,
        "strongest": false,
        "text": null,
        "leader": null
      }
    ]
  },
  "everyLocation": {
    "width": 62.0,
    "height": 112.0,
    "front_label": "FRONT",
    "label_font_mm": 3.7,
    "body": {
      "x": 14.879999999999999,
      "y": 9.0,
      "width": 32.24,
      "height": 94.0
    },
    "body_radius": 9.0272,
    "windows": [
      {
        "x": 20.6832,
        "y": 37.2,
        "width": 20.6336,
        "height": 6.579999999999998
      },
      {
        "x": 21.328,
        "y": 78.56,
        "width": 19.343999999999998,
        "height": 4.700000000000003
      }
    ],
    "zone": {
      "x": 19.3936,
      "y": 80.44,
      "width": 23.2128,
      "height": 7.519999999999996
    },
    "wheels": [
      {
        "code": "front_left_wheel",
        "x": 15.904,
        "y": 22.8,
        "width": 4.4,
        "height": 10,
        "highlighted": false
      },
      {
        "code": "front_right_wheel",
        "x": 41.696,
        "y": 22.8,
        "width": 4.4,
        "height": 10,
        "highlighted": false
      },
      {
        "code": "rear_left_wheel",
        "x": 15.904,
        "y": 79.2,
        "width": 4.4,
        "height": 10,
        "highlighted": true
      },
      {
        "code": "rear_right_wheel",
        "x": 41.696,
        "y": 79.2,
        "width": 4.4,
        "height": 10,
        "highlighted": true
      }
    ],
    "markers": [
      {
        "code": "front_left_wheel",
        "label": "front_left_wheel",
        "value": "10.0 mg",
        "cx": 18.104,
        "cy": 27.8,
        "r": 1.6,
        "strongest": false,
        "text": {
          "x": 13.379999999999999,
          "y": 29.095,
          "anchor": "end"
        },
        "leader": null
      },
      {
        "code": "front_right_wheel",
        "label": "front_right_wheel",
        "value": "17.3 mg",
        "cx": 43.896,
        "cy": 27.8,
        "r": 2.8,
        "strongest": false,
        "text": {
          "x": 48.620000000000005,
          "y": 29.095,
          "anchor": "start"
        },
        "leader": null
      },
      {
        "code": "rear_left_wheel",
        "label": "rear_left_wheel",
        "value": "24.6 mg",
        "cx": 18.104,
        "cy": 84.2,
        "r": 4.0,
        "strongest": false,
        "text": {
          "x": 13.379999999999999,
          "y": 85.495,
          "anchor": "end"
        },
        "leader": null
      },
      {
        "code": "rear_right_wheel",
        "label": "rear_right_wheel",
        "value": "31.9 mg",
        "cx": 43.896,
        "cy": 84.2,
        "r": 1.6,
        "strongest": false,
        "text": {
          "x": 48.620000000000005,
          "y": 86.545,
          "anchor": "start"
        },
        "leader": {
          "x1": 43.896,
          "y1": 84.2,
          "x2": 48.02,
          "y2": 85.25
        }
      },
      {
        "code": "engine_bay",
        "label": "engine_bay",
        "value": "39.2 mg",
        "cx": 31.0,
        "cy": 21.22,
        "r": 2.8,
        "strongest": false,
        "text": {
          "x": 13.379999999999999,
          "y": 22.515,
          "anchor": "end"
        },
        "leader": {
          "x1": 31.0,
          "y1": 21.22,
          "x2": 13.979999999999999,
          "y2": 21.22
        }
      },
      {
        "code": "front_subframe",
        "label": "front_subframe",
        "value": "46.5 mg",
        "cx": 31.0,
        "cy": 32.5,
        "r": 4.0,
        "strongest": false,
        "text": {
          "x": 48.620000000000005,
          "y": 33.905,
          "anchor": "start"
        },
        "leader": {
          "x1": 31.0,
          "y1": 32.5,
          "x2": 48.02,
          "y2": 32.61
        }
      },
      {
        "code": "transmission",
        "label": "transmission",
        "value": "53.8 mg",
        "cx": 31.0,
        "cy": 40.96,
        "r": 1.6,
        "strongest": false,
        "text": {
          "x": 13.379999999999999,
          "y": 42.255,
          "anchor": "end"
        },
        "leader": {
          "x1": 31.0,
          "y1": 40.96,
          "x2": 13.979999999999999,
          "y2": 40.96
        }
      },
      {
        "code": "driveshaft_tunnel",
        "label": "driveshaft_tunnel",
        "value": "61.1 mg",
        "cx": 31.0,
        "cy": 57.88,
        "r": 2.8,
        "strongest": false,
        "text": {
          "x": 48.620000000000005,
          "y": 59.175000000000004,
          "anchor": "start"
        },
        "leader": {
          "x1": 31.0,
          "y1": 57.88,
          "x2": 48.02,
          "y2": 57.88
        }
      },
      {
        "code": "driver_seat",
        "label": "driver_seat",
        "value": "68.4 mg",
        "cx": 25.1968,
        "cy": 51.300000000000004,
        "r": 4.0,
        "strongest": false,
        "text": {
          "x": 13.379999999999999,
          "y": 52.595000000000006,
          "anchor": "end"
        },
        "leader": {
          "x1": 25.1968,
          "y1": 51.300000000000004,
          "x2": 13.979999999999999,
          "y2": 51.300000000000004
        }
      },
      {
        "code": "front_passenger_seat",
        "label": "front_passenger_seat",
        "value": "75.7 mg",
        "cx": 36.803200000000004,
        "cy": 51.300000000000004,
        "r": 1.6,
        "strongest": false,
        "text": {
          "x": 48.620000000000005,
          "y": 52.595000000000006,
          "anchor": "start"
        },
        "leader": {
          "x1": 36.803200000000004,
          "y1": 51.300000000000004,
          "x2": 48.02,
          "y2": 51.300000000000004
        }
      },
      {
        "code": "rear_left_seat",
        "label": "rear_left_seat",
        "value": "83.0 mg",
        "cx": 24.552,
        "cy": 69.16,
        "r": 2.8,
        "strongest": false,
        "text": {
          "x": 13.379999999999999,
          "y": 70.455,
          "anchor": "end"
        },
        "leader": {
          "x1": 24.552,
          "y1": 69.16,
          "x2": 13.979999999999999,
          "y2": 69.16
        }
      },
      {
        "code": "rear_center_seat",
        "label": "rear_center_seat",
        "value": "90.3 mg",
        "cx": 31.0,
        "cy": 71.04,
        "r": 4.0,
        "strongest": false,
        "text": {
          "x": 48.620000000000005,
          "y": 75.265,
          "anchor": "start"
        },
        "leader": {
          "x1": 31.0,
          "y1": 71.04,
          "x2": 48.02,
          "y2": 73.97
        }
      },
      {
        "code": "rear_right_seat",
        "label": "rear_right_seat",
        "value": "97.6 mg",
        "cx": 37.448,
        "cy": 69.16,
        "r": 1.6,
        "strongest": true,
        "text": {
          "x": 48.620000000000005,
          "y": 70.455,
          "anchor": "start"
        },
        "leader": {
          "x1": 37.448,
          "y1": 69.16,
          "x2": 48.02,
          "y2": 69.16
        }
      },
      {
        "code": "rear_subframe",
        "label": "rear_subframe",
        "value": "104.9 mg",
        "cx": 31.0,
        "cy": 80.44,
        "r": 2.8,
        "strongest": false,
        "text": {
          "x": 48.620000000000005,
          "y": 81.735,
          "anchor": "start"
        },
        "leader": {
          "x1": 31.0,
          "y1": 80.44,
          "x2": 48.02,
          "y2": 80.44
        }
      },
      {
        "code": "trunk",
        "label": "trunk",
        "value": "112.2 mg",
        "cx": 31.0,
        "cy": 93.60000000000001,
        "r": 4.0,
        "strongest": false,
        "text": {
          "x": 13.379999999999999,
          "y": 94.89500000000001,
          "anchor": "end"
        },
        "leader": {
          "x1": 31.0,
          "y1": 93.60000000000001,
          "x2": 13.979999999999999,
          "y2": 93.60000000000001
        }
      }
    ]
  }
} satisfies Record<string, Diagram>;

/** The workshop checks of a front-left wheel fault, per language. */
export const WHEEL_FAULT_CHECKS = {
  "en": {
    "checked_title": "Checked",
    "checked": [
      {
        "label": "Wheels/tires",
        "value": "a matching vibration was found"
      },
      {
        "label": "Driveline",
        "value": "no propshaft-order vibration found"
      }
    ],
    "not_checked_title": "Couldn't check",
    "not_checked": [
      {
        "label": "Engine",
        "value": "no engine RPM — connect an OBD-II adapter, or add the top-gear ratio to the car (optional)."
      }
    ],
    "not_applicable_title": "Not applicable",
    "not_applicable": [],
    "references_title": "Car references",
    "references": [
      {
        "label": "Powertrain",
        "value": "not provided; analyzed as a car with a combustion engine"
      },
      {
        "label": "Drive layout",
        "value": "not provided; driveline advice assumes a propshaft to the rear axle"
      },
      {
        "label": "Tire size",
        "value": "circumference 1.984 m (entered by you)"
      },
      {
        "label": "Final drive",
        "value": "not provided"
      },
      {
        "label": "Top gear ratio",
        "value": "not provided"
      },
      {
        "label": "Engine",
        "value": "not known: E1 and E2 tested"
      },
      {
        "label": "Engine RPM",
        "value": "not available"
      }
    ]
  },
  "nl": {
    "checked_title": "Gecontroleerd",
    "checked": [
      {
        "label": "Wielen/banden",
        "value": "een passende trilling gevonden"
      },
      {
        "label": "Aandrijflijn",
        "value": "geen trilling op cardanasorde gevonden"
      }
    ],
    "not_checked_title": "Niet te controleren",
    "not_checked": [
      {
        "label": "Motor",
        "value": "geen motortoerental — sluit een OBD-II-adapter aan, of voeg de hoogste versnelling toe aan de auto (optioneel)."
      }
    ],
    "not_applicable_title": "Niet van toepassing",
    "not_applicable": [],
    "references_title": "Autogegevens",
    "references": [
      {
        "label": "Aandrijving",
        "value": "niet opgegeven; geanalyseerd als auto met verbrandingsmotor"
      },
      {
        "label": "Aangedreven wielen",
        "value": "niet opgegeven; het advies voor de aandrijflijn gaat uit van een cardanas naar de achteras"
      },
      {
        "label": "Bandenmaat",
        "value": "omtrek 1,984 m (door jou ingevoerd)"
      },
      {
        "label": "Eindoverbrenging",
        "value": "niet opgegeven"
      },
      {
        "label": "Hoogste versnelling",
        "value": "niet opgegeven"
      },
      {
        "label": "Motor",
        "value": "onbekend: E1 en E2 getest"
      },
      {
        "label": "Motortoerental",
        "value": "niet beschikbaar"
      }
    ]
  }
} satisfies Record<"en" | "nl", Checks>;
