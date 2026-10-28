const path = require("path");

process.env.MQTT_HOST = process.env.MQTT_HOST || "192.x.x.x";
process.env.MQTT_PORT = process.env.MQTT_PORT || "1883";

module.exports = {
    flowFile: "flows.json",
    uiPort: process.env.PORT || 1880,
    httpAdminRoot: "/red",
    httpStatic: path.join(__dirname, "public"),
    httpStaticRoot: "/",
    contextStorage: {
        default: {
            module: "localfilesystem"
        }
    },
    credentialSecret: false,
    editorTheme: {
        projects: { enabled: false }
    },
    logging: {
        console: {
            level: "info",
            metrics: false,
            audit: false
        }
    }
};
