FROM node:22-alpine AS build
WORKDIR /web
COPY package.json ./
RUN npm install --no-audit --no-fund
COPY public/metadata ./public/metadata
COPY build.mjs index.html style.css config.js jipfit-mark.png ./
COPY publicForecast.mjs LongTerm.jsx longTerm.mjs Personal.jsx Rentals.jsx rentals.mjs jeonseMap.mjs MapLayers.jsx urlState.mjs ./
COPY display.mjs housingAnalysis.mjs tradeSummary.mjs tradePaging.mjs regionBounds.mjs mapHighlights.mjs app.jsx staticData.js mapData.js DistrictMap.jsx MapHoverCard.jsx HoverHint.jsx BasicInfo.jsx basicInfo.mjs Account.jsx PriceCharts.jsx Performance.jsx performance.mjs SearchBar.jsx ComplexList.jsx ComplexDetail.jsx FutureInfo.jsx futureInfo.mjs NearbyInfo.jsx nearbyPlaces.mjs Comparison.jsx Experience.jsx accountCompatibility.mjs FilterPanel.jsx PriceOverview.jsx TradeHistory.jsx chartSeries.mjs SideRail.jsx dongScope.mjs districtRank.mjs ./
RUN npm run build && mkdir -p dist/metadata && if [ -f public/metadata/seoul-forecast-reference.json ]; then cp public/metadata/seoul-forecast-reference.json dist/metadata/; fi

FROM nginx:stable-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist/ /usr/share/nginx/html/
