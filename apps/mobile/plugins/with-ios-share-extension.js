const { withDangerousMod } = require("@expo/config-plugins");
const fs = require("fs");
const path = require("path");

const EXTENSION_NAME = "TasteMapShareExtension";
const EXTENSION_BUNDLE_ID = "com.bryan930316.tastemap.shareextension";

const IDS = {
  target: "A1B2C3D4E5F60718293A0001",
  product: "A1B2C3D4E5F60718293A0002",
  group: "A1B2C3D4E5F60718293A0003",
  info: "A1B2C3D4E5F60718293A0004",
  swift: "A1B2C3D4E5F60718293A0005",
  swiftBuild: "A1B2C3D4E5F60718293A0006",
  frameworks: "A1B2C3D4E5F60718293A0007",
  sources: "A1B2C3D4E5F60718293A0008",
  resources: "A1B2C3D4E5F60718293A0009",
  configList: "A1B2C3D4E5F60718293A000A",
  debug: "A1B2C3D4E5F60718293A000B",
  release: "A1B2C3D4E5F60718293A000C",
  embedPhase: "A1B2C3D4E5F60718293A000D",
  embedBuild: "A1B2C3D4E5F60718293A000E",
  dependency: "A1B2C3D4E5F60718293A000F",
  proxy: "A1B2C3D4E5F60718293A0010",
};

function copyExtensionFiles(projectRoot) {
  const sourceDir = path.join(__dirname, "ios-share-extension");
  const targetDir = path.join(projectRoot, "ios", EXTENSION_NAME);
  fs.mkdirSync(targetDir, { recursive: true });
  for (const file of ["Info.plist", "ShareViewController.swift"]) {
    fs.copyFileSync(path.join(sourceDir, file), path.join(targetDir, file));
  }
}

function insertBeforeEndSection(contents, sectionName, addition) {
  const marker = `/* End ${sectionName} section */`;
  if (!contents.includes(marker)) {
    throw new Error(`Could not find ${sectionName} section in Xcode project.`);
  }
  return contents.replace(marker, `${addition}\n${marker}`);
}

function replaceOnce(contents, needle, replacement) {
  if (!contents.includes(needle)) {
    throw new Error(`Could not patch Xcode project; missing marker:\n${needle}`);
  }
  return contents.replace(needle, replacement);
}

function patchProject(contents, appVersion) {
  if (contents.includes(`${IDS.target} /* ${EXTENSION_NAME} */`)) {
    return contents;
  }

  contents = insertBeforeEndSection(
    contents,
    "PBXBuildFile",
    [
      `\t\t${IDS.swiftBuild} /* ShareViewController.swift in Sources */ = {isa = PBXBuildFile; fileRef = ${IDS.swift} /* ShareViewController.swift */; };`,
      `\t\t${IDS.embedBuild} /* ${EXTENSION_NAME}.appex in Embed App Extensions */ = {isa = PBXBuildFile; fileRef = ${IDS.product} /* ${EXTENSION_NAME}.appex */; settings = {ATTRIBUTES = (RemoveHeadersOnCopy, ); }; };`,
    ].join("\n"),
  );

  contents = contents.replace(
    "/* Begin PBXFileReference section */",
    [
      "/* Begin PBXContainerItemProxy section */",
      `\t\t${IDS.proxy} /* PBXContainerItemProxy */ = {`,
      "\t\t\tisa = PBXContainerItemProxy;",
      "\t\t\tcontainerPortal = 83CBB9F71A601CBA00E9B192 /* Project object */;",
      "\t\t\tproxyType = 1;",
      `\t\t\tremoteGlobalIDString = ${IDS.target};`,
      `\t\t\tremoteInfo = ${EXTENSION_NAME};`,
      "\t\t};",
      "/* End PBXContainerItemProxy section */",
      "",
      "/* Begin PBXCopyFilesBuildPhase section */",
      `\t\t${IDS.embedPhase} /* Embed App Extensions */ = {`,
      "\t\t\tisa = PBXCopyFilesBuildPhase;",
      "\t\t\tbuildActionMask = 2147483647;",
      '\t\t\tdstPath = "";',
      "\t\t\tdstSubfolderSpec = 13;",
      "\t\t\tfiles = (",
      `\t\t\t\t${IDS.embedBuild} /* ${EXTENSION_NAME}.appex in Embed App Extensions */,`,
      "\t\t\t);",
      '\t\t\tname = "Embed App Extensions";',
      "\t\t\trunOnlyForDeploymentPostprocessing = 0;",
      "\t\t};",
      "/* End PBXCopyFilesBuildPhase section */",
      "",
      "/* Begin PBXFileReference section */",
    ].join("\n"),
  );

  contents = insertBeforeEndSection(
    contents,
    "PBXFileReference",
    [
      `\t\t${IDS.product} /* ${EXTENSION_NAME}.appex */ = {isa = PBXFileReference; explicitFileType = "wrapper.app-extension"; includeInIndex = 0; path = ${EXTENSION_NAME}.appex; sourceTree = BUILT_PRODUCTS_DIR; };`,
      `\t\t${IDS.info} /* Info.plist */ = {isa = PBXFileReference; lastKnownFileType = text.plist.xml; path = Info.plist; sourceTree = "<group>"; };`,
      `\t\t${IDS.swift} /* ShareViewController.swift */ = {isa = PBXFileReference; lastKnownFileType = sourcecode.swift; path = ShareViewController.swift; sourceTree = "<group>"; };`,
    ].join("\n"),
  );

  contents = insertBeforeEndSection(
    contents,
    "PBXFrameworksBuildPhase",
    `\t\t${IDS.frameworks} /* Frameworks */ = {\n\t\t\tisa = PBXFrameworksBuildPhase;\n\t\t\tbuildActionMask = 2147483647;\n\t\t\tfiles = (\n\t\t\t);\n\t\t\trunOnlyForDeploymentPostprocessing = 0;\n\t\t};`,
  );

  contents = replaceOnce(
    contents,
    "\t\t\tchildren = (\n\t\t\t\t13B07FAE1A68108700A75B9A /* TasteMap */,",
    `\t\t\tchildren = (\n\t\t\t\t13B07FAE1A68108700A75B9A /* TasteMap */,\n\t\t\t\t${IDS.group} /* ${EXTENSION_NAME} */,`,
  );
  contents = replaceOnce(
    contents,
    "\t\t\tchildren = (\n\t\t\t\t13B07F961A680F5B00A75B9A /* TasteMap.app */,",
    `\t\t\tchildren = (\n\t\t\t\t13B07F961A680F5B00A75B9A /* TasteMap.app */,\n\t\t\t\t${IDS.product} /* ${EXTENSION_NAME}.appex */,`,
  );
  contents = insertBeforeEndSection(
    contents,
    "PBXGroup",
    `\t\t${IDS.group} /* ${EXTENSION_NAME} */ = {\n\t\t\tisa = PBXGroup;\n\t\t\tchildren = (\n\t\t\t\t${IDS.info} /* Info.plist */,\n\t\t\t\t${IDS.swift} /* ShareViewController.swift */,\n\t\t\t);\n\t\t\tpath = ${EXTENSION_NAME};\n\t\t\tsourceTree = "<group>";\n\t\t};`,
  );

  contents = replaceOnce(
    contents,
    "\t\t\t\t13B07F8C1A680F5B00A75B9A /* Frameworks */,\n\t\t\t\t13B07F8E1A680F5B00A75B9A /* Resources */,",
    `\t\t\t\t13B07F8C1A680F5B00A75B9A /* Frameworks */,\n\t\t\t\t13B07F8E1A680F5B00A75B9A /* Resources */,\n\t\t\t\t${IDS.embedPhase} /* Embed App Extensions */,`,
  );
  contents = replaceOnce(
    contents,
    "\t\t\tdependencies = (\n\t\t\t);",
    `\t\t\tdependencies = (\n\t\t\t\t${IDS.dependency} /* PBXTargetDependency */,\n\t\t\t);`,
  );
  contents = insertBeforeEndSection(
    contents,
    "PBXNativeTarget",
    `\t\t${IDS.target} /* ${EXTENSION_NAME} */ = {\n\t\t\tisa = PBXNativeTarget;\n\t\t\tbuildConfigurationList = ${IDS.configList} /* Build configuration list for PBXNativeTarget "${EXTENSION_NAME}" */;\n\t\t\tbuildPhases = (\n\t\t\t\t${IDS.sources} /* Sources */,\n\t\t\t\t${IDS.frameworks} /* Frameworks */,\n\t\t\t\t${IDS.resources} /* Resources */,\n\t\t\t);\n\t\t\tbuildRules = (\n\t\t\t);\n\t\t\tdependencies = (\n\t\t\t);\n\t\t\tname = ${EXTENSION_NAME};\n\t\t\tproductName = ${EXTENSION_NAME};\n\t\t\tproductReference = ${IDS.product} /* ${EXTENSION_NAME}.appex */;\n\t\t\tproductType = "com.apple.product-type.app-extension";\n\t\t};`,
  );

  contents = replaceOnce(
    contents,
    "\t\t\t\t\t13B07F861A680F5B00A75B9A = {\n\t\t\t\t\t\tLastSwiftMigration = 1250;\n\t\t\t\t\t};",
    `\t\t\t\t\t13B07F861A680F5B00A75B9A = {\n\t\t\t\t\t\tLastSwiftMigration = 1250;\n\t\t\t\t\t};\n\t\t\t\t\t${IDS.target} = {\n\t\t\t\t\t\tCreatedOnToolsVersion = 15.0;\n\t\t\t\t\t};`,
  );
  contents = replaceOnce(
    contents,
    "\t\t\ttargets = (\n\t\t\t\t13B07F861A680F5B00A75B9A /* TasteMap */,",
    `\t\t\ttargets = (\n\t\t\t\t13B07F861A680F5B00A75B9A /* TasteMap */,\n\t\t\t\t${IDS.target} /* ${EXTENSION_NAME} */,`,
  );

  contents = insertBeforeEndSection(
    contents,
    "PBXResourcesBuildPhase",
    `\t\t${IDS.resources} /* Resources */ = {\n\t\t\tisa = PBXResourcesBuildPhase;\n\t\t\tbuildActionMask = 2147483647;\n\t\t\tfiles = (\n\t\t\t);\n\t\t\trunOnlyForDeploymentPostprocessing = 0;\n\t\t};`,
  );
  contents = insertBeforeEndSection(
    contents,
    "PBXSourcesBuildPhase",
    `\t\t${IDS.sources} /* Sources */ = {\n\t\t\tisa = PBXSourcesBuildPhase;\n\t\t\tbuildActionMask = 2147483647;\n\t\t\tfiles = (\n\t\t\t\t${IDS.swiftBuild} /* ShareViewController.swift in Sources */,\n\t\t\t);\n\t\t\trunOnlyForDeploymentPostprocessing = 0;\n\t\t};`,
  );
  contents = contents.replace(
    "/* Begin XCBuildConfiguration section */",
    [
      "/* Begin PBXTargetDependency section */",
      `\t\t${IDS.dependency} /* PBXTargetDependency */ = {`,
      "\t\t\tisa = PBXTargetDependency;",
      `\t\t\ttarget = ${IDS.target} /* ${EXTENSION_NAME} */;`,
      `\t\t\ttargetProxy = ${IDS.proxy} /* PBXContainerItemProxy */;`,
      "\t\t};",
      "/* End PBXTargetDependency section */",
      "",
      "/* Begin XCBuildConfiguration section */",
    ].join("\n"),
  );

  const buildSettings = (id, name, debug) =>
    `\t\t${id} /* ${name} */ = {\n\t\t\tisa = XCBuildConfiguration;\n\t\t\tbuildSettings = {\n\t\t\t\tAPPLICATION_EXTENSION_API_ONLY = YES;\n\t\t\t\tCLANG_ENABLE_MODULES = YES;\n\t\t\t\tCURRENT_PROJECT_VERSION = 1;\n\t\t\t\tGENERATE_INFOPLIST_FILE = NO;\n\t\t\t\tINFOPLIST_FILE = ${EXTENSION_NAME}/Info.plist;\n\t\t\t\tIPHONEOS_DEPLOYMENT_TARGET = 15.1;\n\t\t\t\tLD_RUNPATH_SEARCH_PATHS = "$(inherited) @executable_path/Frameworks @executable_path/../../Frameworks";\n\t\t\t\tMARKETING_VERSION = ${appVersion};\n\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER = ${EXTENSION_BUNDLE_ID};\n\t\t\t\tPRODUCT_MODULE_NAME = ${EXTENSION_NAME};\n\t\t\t\tPRODUCT_NAME = ${EXTENSION_NAME};\n\t\t\t\tSKIP_INSTALL = YES;\n${debug ? '\t\t\t\tSWIFT_OPTIMIZATION_LEVEL = "-Onone";\n' : ""}\t\t\t\tSWIFT_VERSION = 5.0;\n\t\t\t\tTARGETED_DEVICE_FAMILY = "1,2";\n\t\t\t};\n\t\t\tname = ${name};\n\t\t};`;

  contents = insertBeforeEndSection(
    contents,
    "XCBuildConfiguration",
    `${buildSettings(IDS.debug, "Debug", true)}\n${buildSettings(IDS.release, "Release", false)}`,
  );
  contents = insertBeforeEndSection(
    contents,
    "XCConfigurationList",
    `\t\t${IDS.configList} /* Build configuration list for PBXNativeTarget "${EXTENSION_NAME}" */ = {\n\t\t\tisa = XCConfigurationList;\n\t\t\tbuildConfigurations = (\n\t\t\t\t${IDS.debug} /* Debug */,\n\t\t\t\t${IDS.release} /* Release */,\n\t\t\t);\n\t\t\tdefaultConfigurationIsVisible = 0;\n\t\t\tdefaultConfigurationName = Release;\n\t\t};`,
  );

  return contents;
}

module.exports = function withIosShareExtension(config) {
  return withDangerousMod(config, [
    "ios",
    async (modConfig) => {
      const projectRoot = modConfig.modRequest.projectRoot;
      const projectName = modConfig.modRequest.projectName;
      copyExtensionFiles(projectRoot);

      const pbxprojPath = path.join(
        projectRoot,
        "ios",
        `${projectName}.xcodeproj`,
        "project.pbxproj",
      );
      // The extension's version MUST match the host app's CFBundleShortVersionString,
      // or iOS silently refuses to register it (it won't appear in any share sheet).
      const appVersion = modConfig.version || "1.0";
      const contents = fs.readFileSync(pbxprojPath, "utf8");
      fs.writeFileSync(pbxprojPath, patchProject(contents, appVersion));

      return modConfig;
    },
  ]);
};
