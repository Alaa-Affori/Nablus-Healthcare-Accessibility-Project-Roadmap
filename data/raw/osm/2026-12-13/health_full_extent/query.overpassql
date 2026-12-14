[out:json][timeout:300][bbox:32.133,35.149,32.304,35.373];

// A. Main healthcare (nodes, ways, relations)
(
  nwr["amenity"~"^(hospital|clinic|doctors|dentist|pharmacy)$"];
  nwr["healthcare"];
)->.health;

// B. Emergency services (separate layer)
nwr["emergency"="ambulance_station"]->.ambulance;

// C. Context only: hospital/clinic building outlines (NOT facilities)
(
  way["building"~"^(hospital|clinic)$"];
  relation["building"~"^(hospital|clinic)$"];
)->.hc_buildings;

// D. Excluded categories (so they are captured even without healthcare=*)
nwr["amenity"~"^(nursing_home|social_facility)$"]->.excluded;

(.health; .ambulance; .hc_buildings; .excluded;);
out meta geom;
