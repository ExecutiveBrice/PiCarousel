"use strict";

SwaggerUIBundle({
    dom_id: "#swagger-ui",
    url: "/openapi.json",
    validatorUrl: null,
    queryConfigEnabled: false,
    supportedSubmitMethods: ["get", "post", "put", "delete"],
});
