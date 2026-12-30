// SPDX-License-Identifier: MIT
// What the vault should do for honest users: deposit, move and withdraw. These pass; the flaws are in test/poc/.
pragma solidity ^0.8.20;

import {Vault} from "../contracts/Vault.sol";

interface Vm {
    function deal(address who, uint256 amount) external;
    function prank(address who) external;
}

contract VaultTest {
    Vm constant vm = Vm(address(uint160(uint256(keccak256("hevm cheat code")))));
    Vault vault;
    address alice = address(0xA11CE);
    address bob = address(0xB0B);

    function setUp() public {
        vault = new Vault();
        vm.deal(alice, 3 ether);
        vm.prank(alice);
        vault.deposit{value: 3 ether}();
    }

    function test_deposit_counts() public view {
        require(vault.balanceOf(alice) == 3 ether, "deposit not counted");
    }

    function test_move_then_withdraw() public {
        vm.prank(alice);
        vault.move(bob, 1 ether);
        vm.prank(bob);
        vault.withdraw(1 ether);
        require(bob.balance == 1 ether && vault.balanceOf(alice) == 2 ether, "move or withdraw is wrong");
    }
}
