[out:json][timeout:240][bbox:32.136,35.153,32.301,35.370];
(
  nwr["place"]["name"];
  nwr["amenity"~"^(university|college|school|kindergarten|townhall|marketplace|bus_station|place_of_worship|police|courthouse|library|fire_station|post_office|community_centre|public_building|social_facility|bank|fuel|cinema|theatre|arts_centre)$"]["name"];
  nwr["junction"~"^(roundabout|circular)$"]["name"];
  nwr["highway"="mini_roundabout"]["name"];
  nwr["tourism"]["name"];
  nwr["historic"]["name"];
  nwr["leisure"~"^(park|stadium|sports_centre|garden|pitch|playground)$"]["name"];
  nwr["shop"~"^(mall|supermarket|department_store)$"]["name"];
  nwr["office"~"^(government|ngo|diplomatic)$"]["name"];
  nwr["building"~"^(university|college|public|government|civic|mosque|church|school)$"]["name"];
  nwr["landuse"~"^(education|cemetery|religious)$"]["name"];
  nwr["amenity"="grave_yard"]["name"];
);
out tags center bb;
